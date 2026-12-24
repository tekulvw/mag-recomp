// Keyboard and mouse button prompts: device choice, placeholder resolution, key labels and the
// seam's guest-memory rewrite. Synthetic inputs only.
#include "mag_game_controls_catalog.h"
#include "mag_game_controls_prompts.h"
#include "player_prompt_labels.h"
#include <array>
#include <cstring>
#include <functional>
#include <iostream>
#include <map>
#include <stdexcept>
#include <string>
#include <vector>
using namespace mag;
static void require(bool ok, const char* why) { if (!ok) throw std::runtime_error(why); }

// The host keyboard layout of the test: empty means "no answer" (US fallback). Labels are kept per
// layout identity, so a test that changes a name changes the identity too (set_host), as a real
// layout switch does; host_layout 0 is a host without an identity.
static std::map<uint32_t, std::string> host_names;
static uint64_t host_layout = 1;
static unsigned host_queries = 0;
extern "C" uint64_t mag_prompt_host_layout(void) { return host_layout; }
static void set_host(uint32_t usage, std::string name) {
    host_names[usage] = std::move(name);
    ++host_layout;
}
extern "C" size_t mag_prompt_host_key_name(uint32_t usage, char* out, size_t capacity) {
    ++host_queries;
    const auto found = host_names.find(usage);
    if (found == host_names.end() || found->second.size() >= capacity) return 0;
    std::memcpy(out, found->second.data(), found->second.size());
    return found->second.size();
}

namespace {
constexpr ActionId Interact = 0x47cc8c92, Fire = 0x58de09cf, Bleedout = 0x40feec35, CycleEquipment = 0xcb535315;

// The game's first controller layout.
inline std::optional<mag::ActionId> first_layout(MagPadButton button) {
    const auto act = [](const char* name) { return mag_game_controls_prompt_action(name); };
    switch (button) {
    case MagPadButton::R1: return act("Fire"); case MagPadButton::L1: return act("AimHold");
    case MagPadButton::R2: return act("SwapNextPri"); case MagPadButton::L2: return act("SwapNextSec");
    case MagPadButton::L3: return act("Sprint"); case MagPadButton::R3: return 0xDB59E9A9u;  // melee
    case MagPadButton::Cross: return act("Jump"); case MagPadButton::Circle: return act("Action");
    case MagPadButton::Square: return act("Reload"); case MagPadButton::Triangle: return act("ChangeStance");
    case MagPadButton::Start: return 0x163AAB24u; case MagPadButton::Select: return act("CommandScreen");
    case MagPadButton::Up: return 0xA5BC1361u; case MagPadButton::Down: return 0x8C2ADBA2u;
    case MagPadButton::Left: return 0xEAB2ACF1u; case MagPadButton::Right: return 0x3D898BBFu;
    }
    return std::nullopt;
}

struct World {
    InputDevice device = InputDevice::KeyboardMouse;
    InputPolicy policy;
    bool pad_live = false;
    uint32_t system_bound = 0;  // by pad channel
    std::function<std::optional<ActionId>(MagPadButton)> layout = first_layout;
    ControlsProfile profile = mag_game_controls_default_profile();
    MagGamePromptSources sources() {
        MagGamePromptSources s;
        s.keyboard_pad_live = [this] { return pad_live; };
        s.system_button_bound = [this](unsigned channel) { return (system_bound >> channel & 1) != 0; };
        s.last_device = [this] { return device; };
        s.policy = [this] { return policy; };
        s.bindings = [this](ActionId action, InputContext context) {
            std::vector<ControlBinding> out;
            for (const auto& b : profile.bindings)
                if (b.action == action && (b.contexts & uint32_t(context)) &&
                    (b.control.source != InputSource::Controller || profile.controller_remap))
                    out.push_back(b);
            return out;
        };
        s.label = mag_prompt_label;
        s.layout = [this](MagPadButton button) { return layout(button); };
        return s;
    }
};

void rebind(ControlsProfile& profile, ActionId action, PhysicalControl control) {
    std::erase_if(profile.bindings, [&](const auto& b) { return b.action == action && b.control.source != InputSource::Controller; });
    profile.bindings.push_back({control, action});
}

void device() {
    World w;
    auto s = w.sources();
    w.policy.mode = InputMode::Auto;
    w.device = InputDevice::None;
    w.policy.controller_connected = false;
    require(mag_game_prompts_keyboard(s), "no press and no controller: keyboard");
    w.policy.controller_connected = true;
    require(mag_game_prompts_keyboard(s), "an idle connected controller does not count before a press");
    w.device = InputDevice::KeyboardMouse;
    require(mag_game_prompts_keyboard(s), "a key press switches to keyboard");
    w.device = InputDevice::Controller;
    w.policy.controller_connected = false;
    require(!mag_game_prompts_keyboard(s), "a controller press switches to controller");
    w.policy.mode = InputMode::KBM;
    require(mag_game_prompts_keyboard(s), "KBM mode always shows keys");
    w.policy.mode = InputMode::Controller;
    w.device = InputDevice::KeyboardMouse;
    require(!mag_game_prompts_keyboard(s), "Controller mode always shows icons");
}

void labels() {
    host_names.clear();
    require(mag_prompt_fallback_label({InputSource::Keyboard, 8}) == "E", "letter");
    require(mag_prompt_fallback_label({InputSource::Keyboard, 30}) == "1", "digit 1");
    require(mag_prompt_fallback_label({InputSource::Keyboard, 39}) == "0", "digit 0");
    require(mag_prompt_fallback_label({InputSource::Keyboard, 44}) == "SPACE", "space");
    require(mag_prompt_fallback_label({InputSource::Keyboard, 40}) == "ENTER", "return");
    require(mag_prompt_fallback_label({InputSource::Mouse, MouseWheelUp}) == "WHEEL UP" &&
                mag_prompt_fallback_label({InputSource::Mouse, MouseWheelDown}) == "WHEEL DN",
            "the wheel's steps");
    require(mag_prompt_fallback_label({InputSource::Keyboard, 225}) == "SHIFT", "left shift");
    require(mag_prompt_fallback_label({InputSource::Keyboard, 62}) == "F5", "function key");
    require(mag_prompt_fallback_label({InputSource::Keyboard, 92}) == "NUM4", "keypad");
    require(mag_prompt_fallback_label({InputSource::Keyboard, 79}) == "RIGHT", "arrow");
    require(mag_prompt_fallback_label({InputSource::Mouse, 0}) == "LMB", "left mouse");
    require(mag_prompt_fallback_label({InputSource::Mouse, 1}) == "RMB", "right mouse");
    require(mag_prompt_fallback_label({InputSource::Mouse, 4}) == "M5", "mouse 5");
    require(mag_prompt_fallback_label({InputSource::Controller, 0}).empty(), "controller has no key label");
    require(mag_prompt_normalize_label("e") == "E", "upper case");
    require(mag_prompt_normalize_label("\xC3\xA9").empty(), "non-ASCII refused");
    require(mag_prompt_normalize_label("Right Shift").empty(), "spaces refused");
    require(mag_prompt_normalize_label("ABCDEFGHI").empty(), "longer than 8 refused");
    // The host layout names layout keys: AZERTY puts A where US has Q.
    set_host(20, "a");
    require(mag_prompt_label({InputSource::Keyboard, 20}) == "A", "host layout letter");
    // Digit row: a symbol unshifted falls back to the digit; a digit or letter is kept.
    set_host(30, "&");
    require(mag_prompt_label({InputSource::Keyboard, 30}) == "1", "digit row symbol uses the digit");
    set_host(31, "2");
    require(mag_prompt_label({InputSource::Keyboard, 31}) == "2", "digit row digit kept");
    // Punctuation follows the layout; an unusable host name falls back.
    set_host(51, "m");
    require(mag_prompt_label({InputSource::Keyboard, 51}) == "M", "punctuation key follows the layout");
    set_host(52, "\xC3\xB9");
    require(mag_prompt_label({InputSource::Keyboard, 52}) == "'", "non-ASCII host name falls back");
    // Keys outside the layout set never ask the host.
    set_host(44, "Leertaste");
    require(mag_prompt_label({InputSource::Keyboard, 44}) == "SPACE", "fixed keys keep their short name");
    host_names.clear();
}

void resolve() {
    host_names.clear();
    World w;
    auto s = w.sources();
    require(mag_game_prompts_label("Action", s) == "E", "[Action] names the Interact key");
    require(mag_game_prompts_label("ContAction", s) == "E", "[ContAction] is the held Interact");
    require(mag_game_prompts_label("Fire", s) == "LMB", "[Fire] names the mouse button");
    require(mag_game_prompts_label("fire", s) == "LMB", "names are case-insensitive");
    require(mag_game_prompts_label("Bleedout", s) == "ENTER", "[Bleedout]");
    require(mag_game_prompts_label("CommandScreen", s) == "TAB", "[CommandScreen] is the Select key");
    require(mag_game_prompts_label("Respawn", s) == "ESC", "[Respawn] is the Start key");
    require(mag_game_prompts_label("NoSuchAction", s).empty(), "unknown name keeps the icon");
    // Menu buttons: the SDK keyboard pad's Cross and Circle keys, whatever the profile binds.
    require(mag_game_prompts_label("OS_Enter", s) == "X", "menu confirm is the pad's Cross key");
    require(mag_game_prompts_label("os_cancel", s) == "C", "menu back is the pad's Circle key");
    // Rebinding: the live profile decides at every request.
    rebind(w.profile, Interact, {InputSource::Keyboard, 9});
    require(mag_game_prompts_label("Action", s) == "F", "rebinding changes the label");
    rebind(w.profile, Fire, {InputSource::Mouse, 2});
    require(mag_game_prompts_label("Fire", s) == "MMB", "rebinding to a mouse button");
    // An action with only a controller binding keeps the icon.
    std::erase_if(w.profile.bindings, [](const auto& b) { return b.action == Bleedout; });
    require(mag_game_prompts_label("Bleedout", s).empty(), "unbound action keeps the icon");
    // Primary before secondary.
    w.profile.bindings.push_back({{InputSource::Keyboard, 11}, CycleEquipment});
    require(mag_game_prompts_label("SwapNextSec", s) == "G", "the first binding in profile order");
}

void rewrite() {
    host_names.clear();
    World w;
    auto s = w.sources();
    const auto text = [&](const char* original) { return mag_game_prompts_rewrite(original, 0, s); };
    require(*text("[Bleedout] NOW") == "(ENTER) NOW", "leading placeholder");
    require(*text("TAP [Action] TO MEND") == "TAP (E) TO MEND", "inner placeholder");
    require(*text("[Bleedout][Action]") == "(ENTER)(E)", "adjacent placeholders");
    require(*text("[Unknown] and [Bleedout]") == "[Unknown] and (ENTER)", "unknown stays");
    require(!text("NO PROMPT HERE"), "no placeholder: unchanged");
    require(!text("[Unknown] ONLY"), "nothing resolvable: unchanged");
    // These name a button: the movie draws its picture, and the texture override puts the key there.
    require(!text("[dPad_LR] CATEGORIES  [PadSquare] FILTER") && !text("[SQUARE] MORE"), "button names keep their picture");
    require(!text("[Action"), "unterminated");
    require(!text("[] [ Action ] [Act-ion]"), "malformed names");
    require(!text("[ThisNameIsLongerThanThirtyTwoChars]"), "name too long");
    require(*text("[[Action]]") == "[(E)]", "nested brackets");
}

// Which placeholders stay because the movie's picture is a drawn key that is right (section 12.3).
void drawn() {
#if defined(MAG_RETAIL_V212)
    constexpr bool V212 = true;
#else
    constexpr bool V212 = false;
#endif
    // A HUD prompt for Interact, the seat's prompts, and a text no table names.
    constexpr uint32_t Hud = 0x1FD8CEC4, Hold = 0x0FAC5DC4, SeatExit = 0x6FC6D08C, SeatNext = 0x84845B94, SeatSmoke = 0xA78AB616,
                       BleedoutText = 0x06EE3CC8, Waypoint = 0xA333EA2E, Other = 0x12345678;
    host_names.clear();
    World w;
    auto s = w.sources();
    const auto is = [&](const char* text, uint32_t id, const char* want) {
        const auto got = mag_game_prompts_rewrite(text, id, s);
        return want ? got && *got == want : !got;
    };
    const auto drawn_key = [&](MagPadButton button) { return mag_game_prompts_button_key(button, s); };

    // Confirm and Back: every bar and prompt with them belongs to a menu, whenever the movie asks.
    for (const bool menu : {true, false}) {
        w.pad_live = menu;
        for (const uint32_t id : {Waypoint, Other, 0u})
            require(is("[OS_Enter] GO", id, nullptr) && is("[OS_Cancel] LEAVE", id, nullptr), "a menu's bar keeps its drawn keys");
    }
    w.pad_live = true;
    require(drawn_key(MagPadButton::Cross) == mag_game_prompts_label("OS_Enter", s) &&
            drawn_key(MagPadButton::Circle) == mag_game_prompts_label("OS_Cancel", s), "and they are the keys that work there");
    w.pad_live = false;

    // Interact in the HUD: the Circle picture is its key while playing.
    require(is("TAP [Action] TO MEND", Hud, nullptr) && is("KEEP [ContAction] TO SET", Hold, nullptr) && is("[Action] OUT", SeatExit, nullptr),
            "the HUD's prompts keep the drawn key");
    require(drawn_key(MagPadButton::Circle) == "E", "which is Interact's");
    rebind(w.profile, Interact, {InputSource::Keyboard, 9});
    require(is("TAP [Action] TO MEND", Hud, nullptr) && drawn_key(MagPadButton::Circle) == "F", "a rebinding shows in the picture");
    // A menu's text about the same control is read while the picture shows the menu's key.
    require(is("TAP [Action] TO MEND", Other, "TAP (F) TO MEND") && is("TAP [Action] TO MEND", 0, "TAP (F) TO MEND"), "a menu's text names it");
    rebind(w.profile, Interact, {InputSource::Keyboard, 6});
    require(is("TAP [Action] TO MEND", Other, nullptr), "unless the menu's key is the same: C");
    w.profile = mag_game_controls_default_profile();

    // Bleed out is on the Cross: its picture is Jump's key while downed.
    require(drawn_key(MagPadButton::Cross) == "SPACE" && is("TAP [Bleedout] TO GIVE UP", BleedoutText, "TAP (ENTER) TO GIVE UP"), "the drawn key would jump");

    // Change seats is on the Triangle, Crouch's button. Crouch's keys change seats on 2.12 alone (2.3).
    require(is("[VSeatNext] MOVE OVER", SeatNext, V212 ? nullptr : "(V) MOVE OVER"), "Change seats");
    require(is("[VSeatNext] MOVE OVER", Other, V212 ? nullptr : "(V) MOVE OVER"), "a menu's Triangle is V, which changes seats too");
    rebind(w.profile, mag_game_controls_prompt_action("VSeatNext"), {InputSource::Keyboard, 13});
    require(is("[VSeatNext] MOVE OVER", Other, "(J) MOVE OVER"), "until the player moves it");
    w.profile = mag_game_controls_default_profile();
    std::erase_if(w.profile.bindings, [](const auto& b) { return b.action == mag_game_controls_prompt_action("ChangeStance") && b.control.source != InputSource::Controller; });
    require(is("[VSeatNext] MOVE OVER", SeatNext, "(V) MOVE OVER"), "no key to draw: named");
    w.profile = mag_game_controls_default_profile();
    // Smoke screen has a picture of its own, known on 2.12 (12.5).
    require(is("[VSmoke] SMOKE", SeatSmoke, V212 ? nullptr : "(B) SMOKE") && is("[VSmoke] SMOKE", Other, "(B) SMOKE"), "Smoke screen");

    // Shoulder, stick and system buttons: the picture is the on-foot key in every context.
    for (const bool menu : {true, false}) {
        w.pad_live = menu;
        require(is("[Fire] [AimHold] [SwapNextPri] [SwapNextSec] [Sprint] [CommandScreen]", Other, nullptr), "drawn keys");
    }
    require(is("[MoveForward]", Other, "(W)") && is("[Jump] [Reload] [ChangeStance]", Other, "(SPACE) (R) (C)"), "no picture, or a face button's");
    // Another controller layout moves the button; the picture moves with it.
    w.layout = [](MagPadButton b) { return b == MagPadButton::R2 ? std::optional(mag_game_controls_prompt_action("Fire")) : b == MagPadButton::R1 ? std::optional<ActionId>(0) : first_layout(b); };
    require(is("[Fire]", Other, nullptr) && mag_game_prompts_gameplay_key(MagPadButton::R2, s) == "LMB", "another layout");
    require(is("[SwapNextPri]", Other, "(Q)"), "an action on no known button");
    // A system button nothing hears: its picture stays the game's, and the text names no dead key.
    w.layout = [](MagPadButton b) { return b == MagPadButton::Select ? std::optional<ActionId>{} : first_layout(b); };
    require(is("[CommandScreen]", Other, nullptr) && drawn_key(MagPadButton::Select).empty(), "no key opens the command screen");
    // Before the layout is read a shoulder's picture is still the game's; a HUD prompt is not seen before then.
    w.layout = [](MagPadButton) { return std::optional<ActionId>{}; };
    require(is("[Fire]", Other, "(LMB)") && is("[Action]", Other, "(E)") && is("[Action]", Hud, nullptr), "no layout yet");
    w.layout = first_layout;

    // The tactical menu's items are the D-pad's directions.
    require(is("[TCM_VoiceChat] [TCM_Frago] [TCM_Abilities]", Other, nullptr), "the D-pad's drawn keys");
    // Each placeholder of a text is decided on its own.
    require(is("[TCM_Frago], [Fire], [Action]", Other, "[TCM_Frago], [Fire], (E)"), "a mixed text");
    // A shoulder button's bare name is in no movie's picture or text field (12.6).
    require(is("L1", 0x11883F4F, nullptr) && is("R3", Other, nullptr), "a button's name is only a text");
}

// Fake big-endian guest memory for the seam.
struct Guest {
    std::vector<uint8_t> bytes = std::vector<uint8_t>(0x20000);
    uint64_t failures = 0;
    static bool read(void* user, uint32_t address, void* out, size_t size) {
        auto* g = static_cast<Guest*>(user);
        if (address < 0x1000 || address + size > g->bytes.size()) return false;
        std::memcpy(out, g->bytes.data() + address, size);
        return true;
    }
    static bool write(void* user, uint32_t address, const void* in, size_t size) {
        auto* g = static_cast<Guest*>(user);
        if (address < 0x1000 || address + size > g->bytes.size()) return false;
        std::memcpy(g->bytes.data() + address, in, size);
        return true;
    }
    void put32(uint32_t address, uint32_t value) {
        for (int i = 0; i < 4; ++i) bytes[address + i] = uint8_t(value >> (24 - 8 * i));
    }
    uint32_t get32(uint32_t address) const {
        return uint32_t(bytes[address]) << 24 | uint32_t(bytes[address + 1]) << 16 | uint32_t(bytes[address + 2]) << 8 | bytes[address + 3];
    }
    void put_string(uint32_t address, const char* text) { std::memcpy(bytes.data() + address, text, std::strlen(text) + 1); }
    std::string string(uint32_t address) const { return reinterpret_cast<const char*>(bytes.data() + address); }
};

// Where the value record keeps its kind (section 12.1), and the word that is not the kind.
#if defined(MAG_RETAIL_V212)
constexpr uint32_t KindWord = 4, OtherWord = 0;
#else
constexpr uint32_t KindWord = 0, OtherWord = 4;
#endif
constexpr uint32_t Record = 0x2000, Text = 0x3000, Scratch = 0x10000;

void seam() {
    host_names.clear();
    World w;
    Guest guest;
    MagGamePrompts prompts({&guest, Guest::read, Guest::write}, Scratch, w.sources());
    std::array<uint64_t, 32> gpr{};
    std::array<double, 32> fpr{};
    const MagGameControlsCpu cpu{gpr, fpr, 0x0053BF44, 1};
    auto deliver = [&](const char* text, uint32_t kind = MagGamePromptStringKind, uint32_t id = 0) {
        guest.put32(Record + OtherWord, 0);
        guest.put32(Record + KindWord, kind);
        guest.put32(Record + 8, Text);
        guest.put_string(Text, text);
        guest.put32(Record - 8, id);  // where the game's handler keeps the text's id
        gpr[3] = Record;
        prompts.dispatch(MagControlsHook::PromptText, cpu);
        const uint32_t seen = guest.get32(Record + 8);
        const std::string result = guest.string(seen);
        gpr[3] = 0;  // the register is not relied on afterwards
        prompts.dispatch(MagControlsHook::PromptTextDone, cpu);
        require(guest.get32(Record + 8) == Text, "the game's pointer is restored after the call");
        require(guest.string(Text) == text, "the game's text is never modified");
        return std::pair{seen, result};
    };
    auto [where, text] = deliver("[Bleedout] CLOSE");
    require(where >= Scratch && where < Scratch + MagGamePromptSlots * MagGamePromptSlotSize, "text written to the scratch ring");
    require(text == "(ENTER) CLOSE", "the movie sees the key");
    require(prompts.rewritten() == 1, "counted");
    auto [where2, text2] = deliver("PRESS [Action] TO MEND");
    require(where2 != where && text2 == "PRESS (E) TO MEND", "next slot");
    require(deliver("TAP [Action] TO MEND", MagGamePromptStringKind, 0x1FD8CEC4).first == Text, "the text's id tells a HUD prompt");
    // Nothing to change: the record is left alone.
    require(deliver("SORT STATS").first == Text, "no placeholder: untouched");
    require(deliver("[Bleedout]", 3).first == Text, "not a string result: untouched");
    require(deliver("[Bleedout]", MagGamePromptStringKind | 0x40).first == Text, "a string the movie system owns: untouched");
    // A controller player keeps the game's text.
    w.device = InputDevice::Controller;
    require(deliver("[Bleedout] CLOSE").first == Text, "controller: untouched");
    w.device = InputDevice::KeyboardMouse;
    // The longest texts with placeholders (the tactical menu's help) are several hundred bytes.
    const std::string help(600, 'A');
    require(deliver(("[Bleedout] " + help).c_str()).second == "(ENTER) " + help, "a long help text");
    // A rewrite that does not fit a slot is refused, visibly.
    rebind(w.profile, mag_game_controls_prompt_action("Jump"), {InputSource::Mouse, MouseWheelUp});
    require(deliver(("[Jump]" + std::string(1014, 'A')).c_str()).first == Text, "too long: untouched");
    require(prompts.failures() == 1, "too long counted");
    // Unreadable record or text: untouched, counted.
    gpr[3] = 0x500;
    prompts.dispatch(MagControlsHook::PromptText, cpu);
    prompts.dispatch(MagControlsHook::PromptTextDone, cpu);
    require(prompts.failures() == 2, "unreadable record counted");
    // The ring wraps: 16 slots, then the first slot again.
    for (unsigned i = 0; i < MagGamePromptSlots; ++i) deliver("[Bleedout]");
    require(prompts.rewritten() == 3 + MagGamePromptSlots, "every rewrite counted");
    // Other events are ignored.
    prompts.dispatch(MagControlsHook::OuterEnter, cpu);
}
}  // namespace

// Labels are drawn every frame: the host is asked once per key and layout, again after a layout
// change, and a rebinding shows the new key at once.
void cache() {
    host_names.clear();
    host_layout = 100;
    host_queries = 0;
    set_host(20, "a");  // AZERTY: A where US has Q
    require(mag_prompt_label({InputSource::Keyboard, 20}) == "A" && host_queries == 1, "first label asks the host");
    for (int frame = 0; frame < 100; ++frame) require(mag_prompt_label({InputSource::Keyboard, 20}) == "A", "cached label");
    require(host_queries == 1, "a cached label does not ask the host again");
    require(mag_prompt_label({InputSource::Keyboard, 44}) == "SPACE" && host_queries == 1, "fixed keys never ask");
    // A host answer that cannot be used is kept as its fallback too.
    set_host(52, "\xC3\xB9");
    const unsigned before = host_queries;
    require(mag_prompt_label({InputSource::Keyboard, 52}) == "'" && mag_prompt_label({InputSource::Keyboard, 52}) == "'" &&
                host_queries == before + 1, "fallback cached");
    // Layout change: the same key gets its new name.
    set_host(20, "q");
    require(mag_prompt_label({InputSource::Keyboard, 20}) == "Q", "a layout change renames the key");
    require(mag_prompt_label({InputSource::Keyboard, 20}) == "Q" && host_queries == before + 2, "the new name is cached");
    // Switching back to an earlier layout identity reuses its names.
    const uint64_t qwerty = host_layout;
    host_layout = 500;
    host_names[20] = "z";
    require(mag_prompt_label({InputSource::Keyboard, 20}) == "Z", "third layout");
    host_layout = qwerty;
    host_names[20] = "q";
    const unsigned again = host_queries;
    require(mag_prompt_label({InputSource::Keyboard, 20}) == "Q" && host_queries == again, "an earlier layout is still known");
    // A host without a layout identity is asked every time.
    host_layout = 0;
    host_names[20] = "w";
    require(mag_prompt_label({InputSource::Keyboard, 20}) == "W" && mag_prompt_label({InputSource::Keyboard, 20}) == "W" &&
                host_queries == again + 2, "no identity: no cache");
    host_layout = 900;
    // Bindings: prompts resolve the live binding every time, so a rebinding shows its key with the
    // cache warm, and a layout change renames the bound key.
    host_names.clear();
    set_host(4, "q");   // the A position
    set_host(20, "a");  // the Q position
    World w;
    auto s = w.sources();
    rebind(w.profile, Interact, {InputSource::Keyboard, 4});
    require(mag_game_prompts_label("Action", s) == "Q", "bound to the A position");
    require(mag_game_prompts_label("Action", s) == "Q", "cached");
    rebind(w.profile, Interact, {InputSource::Keyboard, 20});
    require(mag_game_prompts_label("Action", s) == "A", "a rebinding shows the new key");
    set_host(20, "q");
    require(mag_game_prompts_label("Action", s) == "Q", "a layout change renames the bound key");
    w.pad_live = false;
    rebind(w.profile, 0xc07aa75a /* aim */, {InputSource::Keyboard, 4});
    require(mag_game_prompts_button_key(MagPadButton::L1, s) == "Q", "button prompt follows the binding");
    set_host(4, "a");
    require(mag_game_prompts_button_key(MagPadButton::L1, s) == "A", "button prompt follows the layout");
    rebind(w.profile, 0xc07aa75a, {InputSource::Keyboard, 20});
    require(mag_game_prompts_button_key(MagPadButton::L1, s) == "Q", "button prompt follows a rebinding");
    host_names.clear();
}

// Shoulder and stick prompts (section 12.6): the key that presses the button in the current context.
void buttons() {
    host_names.clear();
    World w;
    auto s = w.sources();
    // In a menu the keyboard pad's keys.
    w.pad_live = true;
    const std::pair<MagPadButton, const char*> menu[] = {{MagPadButton::L1, "Q"}, {MagPadButton::R1, "E"},
        {MagPadButton::L2, "R"}, {MagPadButton::R2, "T"}, {MagPadButton::L3, "F"}, {MagPadButton::R3, "G"},
        {MagPadButton::Cross, "X"}, {MagPadButton::Square, "Z"}};
    for (auto [button, key] : menu) require(mag_game_prompts_button_key(button, s) == key, "menu: the pad's key");
    // Start, Select and the D-pad: the front end reads the pad's keys, a match's menus the player's own.
    constexpr ActionId Start = 0x163AAB24, DpadLeft = 0xEAB2ACF1;
    require(mag_game_prompts_button_key(MagPadButton::Start, s) == "ENTER" && mag_game_prompts_button_key(MagPadButton::Select, s) == "SPACE",
            "the front end: the pad's Return and Space");
    w.system_bound = 1u << 12;  // Start alone
    require(mag_game_prompts_button_key(MagPadButton::Start, s) == "ESC" && mag_game_prompts_button_key(MagPadButton::Select, s) == "SPACE",
            "each button by itself: Escape is Start, Select is still the pad's Space");
    w.system_bound = ~0u;
    require(mag_game_prompts_button_key(MagPadButton::Start, s) == "ESC" && mag_game_prompts_button_key(MagPadButton::Select, s) == "TAB" &&
            mag_game_prompts_button_key(MagPadButton::Left, s) == "LEFT", "a match's menu: Escape, Tab and the arrows");
    for (auto [button, key] : menu) require(mag_game_prompts_button_key(button, s) == key, "the pad's other keys work there");
    constexpr uint32_t OnFoot = uint32_t(InputContext::OnFoot), Menu = uint32_t(InputContext::Menu);
    std::erase_if(w.profile.bindings, [](const auto& b) { return b.action == DpadLeft && b.control.source != InputSource::Controller; });
    require(mag_game_prompts_button_key(MagPadButton::Left, s).empty(), "no key presses it: the game's picture, not the pad's arrow");
    w.profile.bindings.push_back({{InputSource::Keyboard, 13}, DpadLeft, OnFoot | Menu});
    require(mag_game_prompts_button_key(MagPadButton::Left, s) == "J", "a rebinding");
    std::erase_if(w.profile.bindings, [](const auto& b) { return b.action == Start && b.control.source != InputSource::Controller; });
    w.profile.bindings.push_back({{InputSource::Keyboard, 14}, Start, OnFoot});
    require(mag_game_prompts_button_key(MagPadButton::Start, s).empty(), "a key for one kind of menu only is not named");
    w.profile = mag_game_controls_default_profile();
    w.system_bound = 0;
    // On foot the binding of the action the game's controller layout puts on the button.
    w.pad_live = false;
    const std::pair<MagPadButton, const char*> foot[] = {{MagPadButton::L1, "RMB"}, {MagPadButton::R1, "LMB"},
        {MagPadButton::L2, "G"}, {MagPadButton::R2, "Q"}, {MagPadButton::L3, "SHIFT"}, {MagPadButton::R3, "F"},
        {MagPadButton::Cross, "SPACE"}, {MagPadButton::Circle, "E"}, {MagPadButton::Square, "R"}, {MagPadButton::Triangle, "C"}};
    for (auto [button, key] : foot) require(mag_game_prompts_button_key(button, s) == key, "on foot: the bound key");
    rebind(w.profile, 0xc07aa75a /* aim */, {InputSource::Keyboard, 229});
    require(mag_game_prompts_button_key(MagPadButton::L1, s) == "RSHIFT", "a rebinding is followed");
    std::erase_if(w.profile.bindings, [](const auto& b) { return b.action == 0xdb59e9a9 && b.control.source != InputSource::Controller; });
    require(mag_game_prompts_button_key(MagPadButton::R3, s).empty(), "no key: none named");
    // A picture (section 12.5) shows its button's key, or the key of the one action it stands for: the
    // driver's R1 is Smoke screen's key, not Fire's, and a menu does not change it.
    require(mag_game_prompts_picture_key(MagPadButton::R1, "", s) == "LMB", "a button's picture: the button's key");
    require(mag_game_prompts_picture_key(MagPadButton::R1, "VSmoke", s) == "B", "an action's picture: the action's key");
    w.pad_live = true;
    require(mag_game_prompts_picture_key(MagPadButton::R1, "", s) == "E" &&
            mag_game_prompts_picture_key(MagPadButton::R1, "VSmoke", s) == "B", "in a menu");
    w.pad_live = false;
    rebind(w.profile, 0xe3dd5118 /* vsmoke */, {InputSource::Keyboard, 17});
    require(mag_game_prompts_picture_key(MagPadButton::R1, "VSmoke", s) == "N", "the action's rebinding is followed");
    std::erase_if(w.profile.bindings, [](const auto& b) { return b.action == 0xe3dd5118; });
    require(mag_game_prompts_picture_key(MagPadButton::R1, "VSmoke", s).empty(), "no key for the action: the game's icon");
}

int main(int argc, char** argv) {
    try {
        const std::string which = argc > 1 ? argv[1] : "";
        if (which == "device") device();
        else if (which == "buttons") buttons();
        else if (which == "labels") labels();
        else if (which == "cache") cache();
        else if (which == "resolve") resolve();
        else if (which == "rewrite") rewrite();
        else if (which == "drawn") drawn();
        else if (which == "seam") seam();
        else throw std::runtime_error("unknown test");
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
    return 0;
}
