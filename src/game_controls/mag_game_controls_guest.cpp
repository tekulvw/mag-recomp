#include "mag_game_controls_guest.h"
#include "mag_game_controls_catalog.h"
#include <algorithm>
#include <bit>
#include <cmath>
#include <cstring>
#include <numbers>
#include <utility>
// The readers' vtable sets, mouse look states and element kinds, from the selected layout table.
#define MAG_GAME_CONTROLS_LAYOUT_TABLES
#include "mag_game_controls_layout.h"
using namespace mag_guest;

namespace {
constexpr unsigned MaxListNodes = 256;
#if MAG_GAME_CONTROLS_UI_ROUTES
constexpr unsigned MaxPackages = 256, MaxElementRecords = 2048;
#endif

template <class T, size_t N>
bool contains(const T (&values)[N], T value) {
    return std::find(std::begin(values), std::end(values), value) != std::end(values);
}

// Nodes of a doubly linked list at `head`, in order, or nullopt when the list is not well formed
// (section 1): every node pointer-like and distinct, every prev link pointing at its predecessor,
// the head's prev pointing at the last node, and the walk back at the head within 256 nodes.
std::optional<std::vector<uint32_t>> list_nodes(MagGuestReads& r, uint32_t head) {
    const auto first = r.u32(head), last = r.u32(uint64_t(head) + 4);
    if (!first || !last) return {};
    std::vector<uint32_t> nodes;
    uint32_t previous = head, node = *first;
    // A repeated node never leads back to the head (the walk from it would repeat), so the node
    // bound alone rejects such a list: no set of seen nodes is needed.
    while (node != head) {
        if (nodes.size() >= MaxListNodes || !mag_guest_pointer_like(node)) return {};
        const auto back = r.u32(uint64_t(node) + 4), next = r.u32(node);
        if (!back || *back != previous || !next) return {};
        nodes.push_back(node);
        previous = node;
        node = *next;
    }
    if (*last != previous) return {};
    return nodes;
}

// A descriptor pointer stored at `slot` leads to the (entry, table of contents) pair given.
bool descriptor_is(MagGuestReads& r, uint64_t slot, uint32_t entry, uint32_t toc, uint32_t location = 0) {
    const auto descriptor = r.u32(slot);
    if (!descriptor || !mag_guest_pointer_like(*descriptor) || (location && *descriptor != location)) return false;
    const auto e = r.u32(*descriptor), t = r.u32(uint64_t(*descriptor) + 4);
    return e && t && *e == entry && *t == toc;
}

bool base_update(MagGuestReads& r, uint32_t handler) {
    const auto vtable = r.u32(handler);
    return vtable && mag_guest_pointer_like(*vtable) && descriptor_is(r, uint64_t(*vtable) + HandlerUpdateSlot, BaseUpdateEntry, SharedToc);
}

std::optional<std::vector<MagGuestControl>> watched_controls(MagGuestReads& r, uint32_t handler) {
    if (!mag_guest_pointer_like(handler) || handler > 0xFFFFFFEF) return {};
    const auto nodes = list_nodes(r, handler + HandlerList);
    if (!nodes) return {};
    std::vector<MagGuestControl> controls;
    for (uint32_t node : *nodes) {
        const uint64_t record = uint64_t(node) + 8;
        const auto token = r.u32(record + RecordToken), binding = r.u32(record + RecordBinding);
        if (!token || !binding) return {};
        if (!*binding) continue;  // Unmapped control.
        if (!mag_guest_pointer_like(*binding)) return {};
        const auto channel = r.u32(uint64_t(*binding) + 8);
        if (!channel || *channel >= 32) return {};
        controls.push_back({*token, *channel, *binding, uint32_t(record)});
    }
    return controls;
}

std::optional<unsigned> registration_count(MagGuestReads& r, uint32_t handler) {
    const auto nodes = list_nodes(r, InputManager + InputManagerHandlers);
    if (!nodes) return {};
    unsigned count = 0;
    for (uint32_t node : *nodes) {
        const auto registered = r.u32(uint64_t(node) + 8);
        if (!registered) return {};
        count += *registered == handler;
    }
    return count;
}

// The local actor's handle and pool entry: (index<<16|generation, actor).
struct LocalActor {
    uint32_t handle, actor;
};
std::optional<LocalActor> local_actor(MagGuestReads& r) {
    const auto handle = r.u32(ObjectManager + ObjectManagerLocalActor);
    if (!handle || !(*handle >> 16) || !(*handle & 0xFFFF)) return {};
    const auto pool = r.u32(ActorPoolPointer);
    if (!pool || !mag_guest_pointer_like(*pool)) return {};
    const auto actor = r.u32(uint64_t(*pool) + ActorPoolSlots + 4ull * (*handle >> 16));
    if (!actor || !mag_guest_pointer_like(*actor)) return {};
    return LocalActor{*handle, *actor};
}

template <class T>
bool equals(const std::optional<T>& value, T expected) {
    return value && *value == expected;
}

// Check each field before going on. Use the bounds rounded to guest precision so that
// e.g. a gun at exactly half a turn still passes after conversion to a float.
bool gun_axis(MagGuestReads& r, uint64_t gun, const GunAxisLayout& field, bool yaw, double skill, MagGunAxis& axis) {
    const auto read = [&](uint32_t offset, double& out) {
        const auto value = r.f32(gun + offset);
        if (!value || !std::isfinite(*value)) return false;
        out = *value;
        return true;
    };
    constexpr float Pi = std::numbers::pi_v<float>;
    const double range = yaw ? 2 * Pi : Pi / 2;
    if (!read(field.world, axis.world) || std::abs(axis.world) > (yaw ? Pi : Pi / 2) ||
        !read(field.relative, axis.relative) || std::abs(axis.relative) > range ||
        !read(field.low, axis.low) || std::abs(axis.low) > range ||
        !read(field.high, axis.high) || std::abs(axis.high) > range || axis.low - axis.high >= 0.0005 ||
        !read(field.push, axis.push) || std::abs(axis.push) > 1 ||
        !read(field.step, axis.step) || !read(field.correction, axis.correction))
        return false;

    // Only invert a response with the known curve. Bound the original and effective rates.
    const auto valid_top = [](double top) { return top >= 0.05 && top <= 10; };
    const auto valid_ramp = [](double ramp) { return ramp >= 0.5 && ramp <= 100; };
    if (!equals(r.f32(gun + field.exponent), 2.0f) || !equals(r.f32(gun + field.start_push), 0.01f) ||
        !equals(r.f32(gun + field.base_speed), 0.01f) || !read(field.top, axis.top) || !valid_top(axis.top) ||
        !read(field.ramp, axis.ramp) || !valid_ramp(axis.ramp) || !read(field.speed, axis.speed))
        return false;
    if constexpr (GunHasSkills) {
        double plain;
        if (!read(field.plain_speed, plain) || std::abs(plain) > axis.top + 1e-6) return false;
        axis.skill = std::abs(plain) > 0.01 ? axis.speed / plain : skill;
        axis.top *= axis.skill;
        axis.ramp *= axis.skill;
        if (!valid_top(axis.top) || !valid_ramp(axis.ramp)) return false;
    }
    return std::abs(axis.speed) <= axis.top + 1e-6;
}

// Whether a state's id matches; a table without qualified state ids names each movement state by
// its vtable alone (2.2).
constexpr bool state_is(uint8_t a, uint8_t b) {
    if constexpr (StateIdsQualified) return a == b;
    else return true;
}

std::optional<MagGuestOwner> resolve_owner(MagGuestReads& r, uint32_t handler, bool allow_disabled) {
    if (!mag_guest_pointer_like(handler) || handler < 0x1000C) return {};
    MagGuestOwner owner;
    owner.handler = handler;
    owner.controller = handler - ControllerHandler;
    const auto local = local_actor(r);
    if (!local) return {};
    owner.index = local->handle >> 16;
    owner.generation = local->handle & 0xFFFF;
    owner.actor = local->actor;
    const uint64_t actor = owner.actor;
    if (!equals(r.u32(actor + 4), local->handle)) return {};

    const auto actor_vtable = r.u32(actor), controller_vtable = r.u32(owner.controller);
    if (!actor_vtable || !contains(ActorVtables, *actor_vtable) || !controller_vtable ||
        !contains(ControllerVtables, *controller_vtable))
        return {};
    if (!equals(r.u32(uint64_t(owner.controller) + 4), owner.actor) ||
        !equals(r.u32(actor + ActorController), owner.controller) || !equals(r.u32(actor + ActorRemote), 0u) ||
        !equals(r.u32(handler), BaseHandlerVtable))
        return {};

    const auto logic = r.u32(actor + ActorLogic), state = r.u32(actor + ActorState);
    if (!logic || !state || !mag_guest_pointer_like(*logic) || !mag_guest_pointer_like(*state)) return {};
    owner.logic = *logic;
    owner.state = *state;
    if (!equals(r.u32(owner.logic), LogicVtable) || !equals(r.u32(uint64_t(owner.logic) + 4), owner.actor)) return {};
    const auto enabled = r.u8(uint64_t(handler) + HandlerEnabled);
    if (!enabled) return {};
    owner.enabled = *enabled != 0;
    if (!owner.enabled && !allow_disabled) return {};
    if (!equals(r.u32(uint64_t(handler) + HandlerPriority), 0u) || !equals(r.u32(uint64_t(handler) + HandlerSlot), 0u))
        return {};
    if (!equals(registration_count(r, handler), 1u)) return {};

    const auto state_id = r.u8(uint64_t(owner.state) + StateId);
    const auto state_vtable = r.u32(owner.state);
    if (!state_id || !state_vtable || !mag_guest_pointer_like(*state_vtable) ||
        !equals(r.u32(uint64_t(owner.state) + 4), owner.actor))
        return {};
    owner.state_id = *state_id;
    owner.pre_spawn = (state_is(*state_id, PreSpawnStateId) && *state_vtable == PreSpawnStateVtable) ||
                      (state_is(*state_id, AwaitingSpawnStateId) && *state_vtable == AwaitingSpawnStateVtable);
    owner.downed = state_is(*state_id, DownedStateId) && *state_vtable == DownedStateVtable;
    for (const auto& supported : MouseStates)
        if (state_is(supported.id, *state_id) && supported.vtable == *state_vtable) {
            owner.mouse_supported = true;
            owner.aim = supported.aim;
        }
    return owner;
}

#if MAG_GAME_CONTROLS_UI_ROUTES
// Visits the element of every active record in every active UI package (5.4 and 5.5 bounds).
// Returns false when the package or element vectors are malformed or `visit` rejects an element.
template <class Visit>
bool visit_active_elements(MagGuestReads& r, uint32_t max_element, Visit visit) {
    const auto begin = r.u32(UiManager + UiManagerPackagesBegin), end = r.u32(UiManager + UiManagerPackagesEnd);
    if (!begin || !end || *begin > *end) return false;
    const uint32_t size = *end - *begin;
    if (size % 4 || size / 4 > MaxPackages || (size && !mag_guest_pointer_like(*begin))) return false;
    unsigned records = 0;
    for (uint32_t i = 0; i < size / 4; ++i) {
        const auto package = r.u32(uint64_t(*begin) + 4ull * i);
        if (!package || !mag_guest_pointer_like(*package)) return false;
        const auto flags = r.u32(uint64_t(*package) + PackageFlags);
        if (!flags) return false;
        if (!(*flags & 2)) continue;
        const auto first = r.u32(uint64_t(*package) + 4), past = r.u32(uint64_t(*package) + 8);
        if (!first || !past || *first > *past) return false;
        const uint32_t bytes = *past - *first;
        if (bytes % ElementRecordStride || (bytes && !mag_guest_pointer_like(*first))) return false;
        records += bytes / ElementRecordStride;
        if (records > MaxElementRecords) return false;
        for (uint32_t offset = 0; offset < bytes; offset += ElementRecordStride) {
            const auto element = r.u32(uint64_t(*first) + offset + ElementRecordElement);
            if (!element) return false;
            if (!*element) continue;  // Empty slot.
            if (!mag_guest_pointer_like(*element) || *element > max_element) return false;
            const auto properties = r.u32(uint64_t(*element) + ElementProperties);
            if (!properties || !mag_guest_pointer_like(*properties)) return false;
            const auto active = r.u32(uint64_t(*properties) + PropertiesActive);
            if (!active) return false;
            if (!(*active & 2)) continue;
            if (!visit(*element)) return false;
        }
    }
    return true;
}

const ElementType* element_type(uint32_t primary, uint32_t secondary) {
    for (const auto& type : ElementTypes)
        if (type.primary == primary && type.secondary == secondary) return &type;
    return nullptr;
}

// One active UI element under the gameplay rules of 5.4. Appends a scripted element's handler.
bool gameplay_element(MagGuestReads& r, uint32_t element, std::vector<uint32_t>& routes) {
    const auto primary = r.u32(element), secondary = r.u32(uint64_t(element) + 4);
    if (!primary || !secondary) return false;
    const auto* type = element_type(*primary, *secondary);
    if (!type || !descriptor_is(r, uint64_t(*secondary) + HandlerUpdateSlot, BaseUpdateEntry, SharedToc)) return false;
    const uint64_t handler = uint64_t(element) + 4;
    const auto enabled = r.u8(handler + HandlerEnabled);
    if (!enabled) return false;
    if (!*enabled) return true;
    const auto fixed = r.u32(handler + HandlerFixedMask), mapped = r.u32(handler + HandlerMappedMask);
    if (!fixed || !mapped) return false;
    if (type->kind == ElementKind::Scripted) {
        if (!descriptor_is(r, uint64_t(*secondary) + HandlerCallbackSlot, ScriptedCallbackEntry, SharedToc, ScriptedCallbackDescriptor) ||
            !list_nodes(r, uint32_t(handler + HandlerList)))
            return false;
        routes.push_back(uint32_t(handler));
        return true;
    }
    const uint64_t head = handler + HandlerList;
    return equals(r.u32(head), uint32_t(head)) && equals(r.u32(head + 4), uint32_t(head)) && !*fixed && !*mapped;
}
#endif  // MAG_GAME_CONTROLS_UI_ROUTES

// 5.4: the application's current state id, read only from a machine of the expected class.
std::optional<uint32_t> app_state_id(MagGuestReads& r) {
    if constexpr (!AppStatePointer) return {};
    const auto machine = r.u32(AppStatePointer);
    if (!machine || !mag_guest_pointer_like(*machine) || !equals(r.u32(*machine), AppStateMachineVtable)) return {};
    return r.u32(uint64_t(*machine) + AppStateCurrent);
}

// 5.5 base route: accepted when disabled, listed once when enabled with readable list and masks.
bool base_route(MagGuestReads& r, uint32_t handler, std::vector<uint32_t>& listed) {
    if (!mag_guest_pointer_like(handler) || handler > 0xFFFFFFB3 || !base_update(r, handler)) return false;
    const auto enabled = r.u8(uint64_t(handler) + HandlerEnabled);
    if (!enabled) return false;
    if (!*enabled) return true;
    if (!list_nodes(r, handler + HandlerList) || !r.u32(uint64_t(handler) + HandlerFixedMask) ||
        !r.u32(uint64_t(handler) + HandlerMappedMask))
        return false;
    if (std::find(listed.begin(), listed.end(), handler) != listed.end()) return false;
    listed.push_back(handler);
    return true;
}
}  // namespace

bool MagGuestReads::bytes(uint64_t address, void* output, size_t size) {
    if (!remaining_ || !memory_.read || !size || address > 0xFFFFFFFFull || size > 0x100000000ull - address)
        return false;
    --remaining_;
    return memory_.read(memory_.user, uint32_t(address), output, size);
}
std::optional<uint8_t> MagGuestReads::u8(uint64_t address) {
    uint8_t value;
    if (!bytes(address, &value, 1)) return {};
    return value;
}
std::optional<uint16_t> MagGuestReads::u16(uint64_t address) {
    uint8_t b[2];
    if (!bytes(address, b, 2)) return {};
    return uint16_t(b[0] << 8 | b[1]);
}
std::optional<uint32_t> MagGuestReads::u32(uint64_t address) {
    uint8_t b[4];
    if (!bytes(address, b, 4)) return {};
    return uint32_t(b[0]) << 24 | uint32_t(b[1]) << 16 | uint32_t(b[2]) << 8 | b[3];
}
std::optional<float> MagGuestReads::f32(uint64_t address) {
    const auto word = u32(address);
    if (!word) return {};
    return std::bit_cast<float>(*word);
}
bool MagGuestReads::write_bytes(uint64_t address, const void* input, size_t size) {
    if (!memory_.write || !size || address > 0xFFFFFFFFull || size > 0x100000000ull - address) return false;
    return memory_.write(memory_.user, uint32_t(address), input, size);
}
bool MagGuestReads::write_u32(uint64_t address, uint32_t value) {
    const uint8_t b[4] = {uint8_t(value >> 24), uint8_t(value >> 16), uint8_t(value >> 8), uint8_t(value)};
    return write_bytes(address, b, 4);
}
bool MagGuestReads::write_f32(uint64_t address, float value) {
    return write_u32(address, std::bit_cast<uint32_t>(value));
}

bool mag_guest_same_owner(const MagGuestOwner& a, const MagGuestOwner& b) {
    return a.actor == b.actor && a.index == b.index && a.generation == b.generation &&
           a.controller == b.controller && a.logic == b.logic && a.handler == b.handler;
}

namespace {
void put_word(MagGuestTuple& tuple, size_t at, uint32_t value) {
    for (int i = 0; i < 4; ++i) tuple[at + i] = uint8_t(value >> (24 - 8 * i));
}
uint32_t get_word(const MagGuestTuple& tuple, size_t at) {
    return uint32_t(tuple[at]) << 24 | uint32_t(tuple[at + 1]) << 16 | uint32_t(tuple[at + 2]) << 8 | tuple[at + 3];
}
}  // namespace
MagGuestTuple mag_guest_tuple(float value, float seconds, uint32_t phase, uint32_t events) {
    MagGuestTuple tuple{};
    put_word(tuple, 0, std::bit_cast<uint32_t>(value));
    put_word(tuple, 4, std::bit_cast<uint32_t>(seconds));
    put_word(tuple, 8, phase);
    put_word(tuple, 12, events);
    return tuple;
}
MagGuestTuple mag_guest_neutral_tuple() { return mag_guest_tuple(0.0f, 0.0f, 7, 0); }
float mag_guest_tuple_value(const MagGuestTuple& tuple) { return std::bit_cast<float>(get_word(tuple, 0)); }
float mag_guest_tuple_seconds(const MagGuestTuple& tuple) { return std::bit_cast<float>(get_word(tuple, 4)); }
uint32_t mag_guest_tuple_phase(const MagGuestTuple& tuple) { return get_word(tuple, 8); }

std::optional<MagGuestOwner> MagGameControlsGuest::resolve_owner(uint32_t handler, bool allow_disabled) const {
    auto r = reads();
    return ::resolve_owner(r, handler, allow_disabled);
}

std::optional<MagGuestOwner> MagGameControlsGuest::local_owner() const {
    auto r = reads();
    const auto local = local_actor(r);
    if (!local) return {};
    const auto controller = r.u32(uint64_t(local->actor) + ActorController);
    if (!controller || uint64_t(*controller) + ControllerHandler > 0xFFFFFFFFull) return {};
    return ::resolve_owner(r, *controller + ControllerHandler, true);
}

bool MagGameControlsGuest::owner_matches(const MagGuestOwner& owner) const {
    auto r = reads();
    const auto local = local_actor(r);
    const uint64_t actor = owner.actor;
    return local && local->handle == (owner.index << 16 | owner.generation) && local->actor == owner.actor &&
           equals(r.u32(actor + 4), local->handle) && equals(r.u32(actor + ActorController), owner.controller) &&
           equals(r.u32(uint64_t(owner.controller) + 4), owner.actor) && equals(r.u32(actor + ActorLogic), owner.logic) &&
           equals(r.u32(uint64_t(owner.logic) + 4), owner.actor);
}

std::optional<MagGuestOwner> MagGameControlsGuest::owner_of_actor(uint32_t actor) const {
    if (!mag_guest_pointer_like(actor)) return {};
    auto r = reads();
    const auto controller = r.u32(uint64_t(actor) + ActorController);
    if (!controller || uint64_t(*controller) + ControllerHandler > 0xFFFFFFFFull) return {};
    auto owner = ::resolve_owner(r, *controller + ControllerHandler, true);
    if (!owner || owner->actor != actor) return {};
    return owner;
}

std::optional<MagGun> MagGameControlsGuest::gun(uint32_t handler, MagGunSkills& skills, MagGunIdentity* identity) const {
    if (identity) *identity = {};
    const auto previous = std::exchange(skills, MagGunSkills{});
    auto r = reads();
    if (handler != GunHandler || !equals(r.u32(GunControllerState), 2u) ||
        !equals(r.u32(GunController), GunControllerVtable) || !equals(r.u32(handler), GunHandlerVtable))
        return {};
    const auto pointer = r.u32(GunPointer);
    if (!pointer || !mag_guest_pointer_like(*pointer)) return {};
    const uint64_t g = *pointer;
    if (!equals(r.u32(g), GunVtable) || !equals(r.u32(g + GunOwner), GunController)) return {};
    const auto vehicle = r.u16(g + GunVehicle).value_or(0);
    if (!vehicle) return {};
    if (identity) *identity = {*pointer, vehicle};
    if constexpr (GunMotionController != 0)
        if (!equals(r.u32(GunMotionController), 0xFFFFFFFFu)) return {};
    if (!equals(r.u32(GunInvertState), 2u)) return {};
    const auto inverted = r.u8(GunInvert);
    if (!inverted) return {};

    MagGun result{};
    result.pointer = *pointer;
    result.inverted = *inverted != 0;
    const bool same = result.pointer == previous.pointer;
    if (!gun_axis(r, g, GunYaw, true, same ? previous.yaw : 1, result.yaw) ||
        !gun_axis(r, g, GunPitch, false, same ? previous.pitch : 1, result.pitch))
        return {};
    skills = {result.pointer, result.yaw.skill, result.pitch.skill};
    return result;
}

std::optional<std::vector<MagGuestControl>> MagGameControlsGuest::watched_controls(uint32_t handler) const {
    auto r = reads();
    return ::watched_controls(r, handler);
}

std::optional<unsigned> MagGameControlsGuest::registration_count(uint32_t handler) const {
    auto r = reads();
    return ::registration_count(r, handler);
}

std::optional<bool> MagGameControlsGuest::removal_pending(uint32_t handler) const {
    auto r = reads();
    const auto current = r.u32(ProcessingState + ProcessingCurrent);
    if (!current) return {};
    if (*current != handler) return false;
    const auto deferred = r.u8(ProcessingState + ProcessingDeferred);
    if (!deferred) return {};
    return *deferred != 0;
}

std::optional<uint32_t> MagGameControlsGuest::app_state() const {
    auto r = reads();
    return app_state_id(r);
}
bool MagGameControlsGuest::round_results() const { return equals(app_state(), AppStatePostgame); }

std::optional<std::vector<uint32_t>> MagGameControlsGuest::gameplay_routes() const {
    auto r = reads();
    if (!equals(r.u32(PauseState + PauseStatePaused), 0u)) return {};
    // The round is over and its results are up. Only that state, positively read, stops gameplay: an
    // unknown one leaves the rules below as they are.
    if (equals(app_state_id(r), AppStatePostgame)) return {};
    std::vector<uint32_t> routes;
#if MAG_GAME_CONTROLS_UI_ROUTES
    if (!visit_active_elements(r, 0xFFFFFFFF, [&](uint32_t element) { return gameplay_element(r, element, routes); }))
        return {};
#endif
    // Without UI routes (a table whose UI layout is not qualified) gameplay needs only no pause and no
    // results; the owner's own checks (5.1) and a menu's hold on look (7.2) still keep menus native.
    return routes;
}

std::optional<std::vector<uint32_t>> MagGameControlsGuest::system_routes(std::vector<uint32_t>* registered) const {
    auto r = reads();
    const auto nodes = list_nodes(r, InputManager + InputManagerHandlers);
    if (!nodes) return {};
    std::vector<uint32_t> listed;
    unsigned ui_registrations = 0;
    for (uint32_t node : *nodes) {
        const auto handler = r.u32(uint64_t(node) + 8);
        if (!handler) return {};
        // A table without the UI handler's address knows it by its vtable alone.
        if (UiHandler ? *handler == UiHandler : equals(r.u32(*handler), UiHandlerVtable)) {
            ++ui_registrations;
            continue;
        }
        if (!mag_guest_pointer_like(*handler) || !equals(r.u32(uint64_t(*handler) + HandlerSlot), 0u) ||
            !base_route(r, *handler, listed))
            return {};
    }
    if constexpr (UiHandlerRegistered) {
        if (ui_registrations != 1 || !equals(r.u32(UiHandler), UiHandlerVtable)) return {};
    } else if (ui_registrations > 1) {
        return {};
    }
    if (!descriptor_is(r, uint64_t(UiHandlerVtable) + HandlerUpdateSlot, UiUpdateEntry, SharedToc, UiUpdateDescriptor))
        return {};
    // The routes listed so far are the enabled handlers registered with the input manager.
    if (registered) registered->assign(listed.begin(), listed.end());
#if MAG_GAME_CONTROLS_UI_ROUTES
    if (!visit_active_elements(r, 0xFFFFFFAB, [&](uint32_t element) { return base_route(r, element + 4, listed); }))
        return {};
#endif
    return listed;
}

std::optional<bool> MagGameControlsGuest::neutral_look(uint32_t handler) const {
    auto r = reads();
    const auto controls = ::watched_controls(r, handler);
    if (!controls) return {};
    unsigned present = 0;
    bool neutral = true;
    for (const auto& control : *controls) {
        const unsigned bit = mag_game_controls_look_bit(control.token);
        if (!bit) continue;
        const auto value = r.f32(InputManager + InputManagerChannels + 4ull * control.channel);
        if (!value) return {};
        present |= bit;
        neutral = neutral && *value == 0.0f;
    }
    if (present != 0xF) return {};
    return neutral;
}

bool MagGameControlsGuest::base_update(uint32_t handler) const {
    auto r = reads();
    return mag_guest_pointer_like(handler) && ::base_update(r, handler);
}

bool MagGameControlsGuest::freshly_constructed(uint32_t handler, uint32_t priority, uint32_t slot) const {
    if (!mag_guest_pointer_like(handler)) return false;
    auto r = reads();
    const uint64_t h = handler, head = h + HandlerList;
    const auto enabled = r.u8(h + HandlerEnabled);
    return equals(r.u32(h), BaseHandlerVtable) && equals(r.u32(head), uint32_t(head)) &&
           equals(r.u32(head + 4), uint32_t(head)) && equals(r.u32(h + HandlerPriority), priority) &&
           equals(r.u32(h + HandlerSlot), slot) && enabled && *enabled &&
           equals(r.u32(h + HandlerFixedMask), 0u) && equals(r.u32(h + HandlerMappedMask), 0u);
}

bool MagGameControlsGuest::clean_assist_record(uint32_t record) const {
    auto r = reads();
    const uint64_t a = record;
    for (uint32_t offset : AssistCleanWords)
        if (!equals(r.u32(a + offset), 0u)) return false;
    for (uint32_t offset : AssistCleanZeros)
        if (!equals(r.f32(a + offset), 0.0f)) return false;
    for (uint32_t offset : AssistCleanOnes)
        if (!equals(r.f32(a + offset), 1.0f)) return false;
    return true;
}
