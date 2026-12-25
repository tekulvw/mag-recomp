#include "mag_game_controls_prompts.h"
#include "mag_game_controls_catalog.h"
#include "mag_game_controls_layout.h"
#include <algorithm>
#include <array>
#include <atomic>
#include <cstdio>
#include <mutex>

using namespace mag;

namespace {
bool name_char(char c) {
    return (c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') || (c >= '0' && c <= '9') || c == '_';
}
uint32_t be32(const uint8_t* bytes) {
    return uint32_t(bytes[0]) << 24 | uint32_t(bytes[1]) << 16 | uint32_t(bytes[2]) << 8 | bytes[3];
}
void put_be32(uint8_t* bytes, uint32_t value) {
    for (int i = 0; i < 4; ++i) bytes[i] = uint8_t(value >> (24 - 8 * i));
}
}  // namespace

bool mag_game_prompts_keyboard(const MagGamePromptSources& sources) {
    const InputPolicy policy = sources.policy ? sources.policy() : InputPolicy{};
    if (policy.mode == InputMode::KBM) return true;
    if (policy.mode == InputMode::Controller) return false;
    // Before any press, keyboard and mouse: a connected controller counts only once it has sent a
    // button, trigger or stick press (Windows reports an idle XInput pad on many PCs).
    return (sources.last_device ? sources.last_device() : InputDevice::None) != InputDevice::Controller;
}

std::string mag_game_prompts_label(std::string_view name, const MagGamePromptSources& sources) {
    if (!sources.label) return {};
    // The menu confirm and back placeholders name the SDK keyboard pad's Cross and Circle keys: the
    // menus that show them read that pad, and a movie often fetches its menu text while the player
    // is still on foot, so the context at request time cannot tell.
    const uint32_t token = mag_game_controls_name_token(name);
    if (token == mag_game_controls_name_token("os_enter"))
        return sources.label({InputSource::Keyboard, mag_game_controls_pad_layout_key(MagPadButton::Cross)});
    if (token == mag_game_controls_name_token("os_cancel"))
        return sources.label({InputSource::Keyboard, mag_game_controls_pad_layout_key(MagPadButton::Circle)});
    const ActionId action = mag_game_controls_prompt_action(name);
    if (!action || !sources.bindings) return {};
    for (const auto& binding : sources.bindings(action, InputContext::OnFoot)) {
        if (binding.control.source == InputSource::Controller) continue;
        if (auto label = sources.label(binding.control); !label.empty()) return label;
    }
    return {};
}

namespace {
// The first keyboard or mouse control bound to an action on foot.
std::string bound_key(ActionId action, const MagGamePromptSources& sources) {
    if (!action || !sources.bindings || !sources.label) return {};
    for (const auto& bound : sources.bindings(action, InputContext::OnFoot)) {
        if (bound.control.source == InputSource::Controller) continue;
        if (auto label = sources.label(bound.control); !label.empty()) return label;
    }
    return {};
}
}  // namespace

namespace {
constexpr MagPadButton all_buttons[] = {
    MagPadButton::Up, MagPadButton::Down, MagPadButton::Left, MagPadButton::Right, MagPadButton::Triangle, MagPadButton::Cross,
    MagPadButton::Square, MagPadButton::Circle, MagPadButton::L1, MagPadButton::L2, MagPadButton::R1, MagPadButton::R2,
    MagPadButton::Start, MagPadButton::Select, MagPadButton::L3, MagPadButton::R3};
// The game's pad channel of a button (section 7.4).
size_t channel_of(MagPadButton button) {
    switch (button) {
    case MagPadButton::Up: return 0; case MagPadButton::Down: return 1;
    case MagPadButton::Left: return 2; case MagPadButton::Right: return 3;
    case MagPadButton::Triangle: return 4; case MagPadButton::Cross: return 5;
    case MagPadButton::Square: return 6; case MagPadButton::Circle: return 7;
    case MagPadButton::L1: return 8; case MagPadButton::L2: return 9;
    case MagPadButton::R1: return 10; case MagPadButton::R2: return 11;
    case MagPadButton::Start: return 12; case MagPadButton::Select: return 13;
    case MagPadButton::L3: return 14; case MagPadButton::R3: return 15;
    }
    return 0;
}
// The catalog's action for a system button: Start, Select or a D-pad direction; 0 for any other button.
ActionId system_action(MagPadButton button) {
    for (const auto& action : mag_game_controls_actions())
        if (action.system_channel == int(channel_of(button))) return action.id;
    return 0;
}
// The first key or mouse button that presses a system button in every in-match menu. A menu that leaves
// the match running is read with the on-foot bindings, any other with the menu's (section 8.2).
std::string system_key(ActionId action, const MagGamePromptSources& sources) {
    if (!sources.bindings) return {};
    const auto on_foot = sources.bindings(action, InputContext::OnFoot);
    for (const auto& bound : sources.bindings(action, InputContext::Menu)) {
        if (bound.control.source == InputSource::Controller) continue;
        if (std::none_of(on_foot.begin(), on_foot.end(), [&](const auto& b) { return b.control == bound.control; })) continue;
        if (auto label = sources.label(bound.control); !label.empty()) return label;
    }
    return {};
}
}  // namespace

std::string mag_game_prompts_button_key(MagPadButton button, const MagGamePromptSources& sources) {
    if (!sources.label) return {};
    if (sources.keyboard_pad_live && sources.keyboard_pad_live()) {
        const ActionId system = system_action(button);
        if (system && sources.system_button_bound && sources.system_button_bound(unsigned(mag_game_controls_action(system)->system_channel)))
            return system_key(system, sources);
        return sources.label({InputSource::Keyboard, mag_game_controls_pad_layout_key(button)});
    }
    return mag_game_prompts_gameplay_key(button, sources);
}

std::string mag_game_prompts_gameplay_key(MagPadButton button, const MagGamePromptSources& sources) {
    const auto action = sources.layout ? sources.layout(button) : std::nullopt;
    return action ? bound_key(*action, sources) : std::string{};
}

namespace {
std::array<std::atomic<ActionId>, MagGamePromptChannels> active_layout{};
std::atomic<bool> layout_known{false};
}  // namespace

void mag_game_prompts_set_layout(std::span<const ActionId, MagGamePromptChannels> actions) {
    for (size_t i = 0; i < actions.size(); ++i) active_layout[i].store(actions[i], std::memory_order_relaxed);
    layout_known.store(true, std::memory_order_release);
}
std::optional<ActionId> mag_game_prompts_layout(MagPadButton button) {
    if (!layout_known.load(std::memory_order_acquire)) return std::nullopt;
    return active_layout[channel_of(button)].load(std::memory_order_relaxed);
}

MagGamePromptInputs mag_game_prompts_inputs(const MagGamePromptSources& sources) {
    MagGamePromptInputs in;
    in.keyboard = mag_game_prompts_keyboard(sources);
    if (!in.keyboard) return in;
    in.pad_live = sources.keyboard_pad_live && sources.keyboard_pad_live();
    in.revision = sources.revision ? sources.revision() : 0;
    for (const auto button : all_buttons) {
        const size_t channel = channel_of(button);
        if (sources.system_button_bound && sources.system_button_bound(unsigned(channel))) in.system_buttons |= 1u << channel;
        if (sources.element_button && sources.element_button(unsigned(channel))) in.element_buttons |= 1u << channel;
        if (sources.layout) in.layout[channel] = sources.layout(button);
    }
    return in;
}

std::string mag_game_prompts_element_key(MagPadButton button, const MagGamePromptSources& sources) {
    const auto channel = unsigned(channel_of(button));
    const bool shoulder = channel >= channel_of(MagPadButton::L1) && channel <= channel_of(MagPadButton::R2);
    return shoulder && sources.element_button && sources.element_button(channel) ? mag_game_prompts_gameplay_key(button, sources)
                                                                                 : std::string{};
}

std::string mag_game_prompts_picture_key(MagPadButton button, std::string_view action, const MagGamePromptSources& sources) {
    return action.empty() ? mag_game_prompts_button_key(button, sources) : mag_game_prompts_label(action, sources);
}

namespace {
// The HUD's own prompts, by text id: what Interact does here (hold and press), and a seat's exit, change
// of seats and smoke screen. The same ids on both images; no menu's movie asks for them.
constexpr uint32_t play_texts[] = {
    0xA21EBCC0, 0x0FAC5DC4, 0xCEF2FE98, 0x68A9BDD8, 0x3664F780, 0x70BE9EF4,                          // hold
    0x704849E2, 0x04F155A9, 0x26BCB078, 0x37BAED4E, 0xE50C2841, 0x13AC210F, 0xA32F57A2, 0x1FD8CEC4,  // press
    0xA2F39ADB, 0x0AFFCF38, 0x6FC6D08C, 0x84845B94, 0xA78AB616};
bool play_text(uint32_t id) { return std::find(std::begin(play_texts), std::end(play_texts), id) != std::end(play_texts); }

// The buttons the game gives these actions in every one of its controller layouts.
struct FixedButton { const char* name; MagPadButton button; };
constexpr FixedButton fixed_buttons[] = {
    {"Action", MagPadButton::Circle}, {"ChangeStance", MagPadButton::Triangle}, {"Jump", MagPadButton::Cross},
    {"Bleedout", MagPadButton::Cross}, {"VSeatNext", MagPadButton::Triangle}, {"VSmoke", MagPadButton::R1}};
}  // namespace

bool mag_game_prompts_picture_right(std::string_view name, uint32_t text, const MagGamePromptSources& sources) {
    // Confirm and Back: every text with them belongs to a menu, and a menu's Cross and Circle pictures
    // show the same keyboard pad keys as mag_game_prompts_label.
    const uint32_t token = mag_game_controls_name_token(name);
    if (token == mag_game_controls_name_token("os_enter") || token == mag_game_controls_name_token("os_cancel")) return true;
    const ActionId action = mag_game_controls_prompt_action(name);
    if (!action || !sources.bindings || !sources.label) return false;
    // The tactical menu's items are D-pad directions. The game was never seen to watch these actions by
    // name, so their own keys are not named. The picture shows the direction's key where that works (12.6).
    for (const char* item : {"TCM_VoiceChat", "TCM_Frago", "TCM_Abilities"})
        if (action == mag_game_controls_prompt_action(item)) return true;

    const auto layout = [&](MagPadButton button) { return sources.layout ? sources.layout(button) : std::nullopt; };
    std::optional<MagPadButton> button;
    for (const auto& fixed : fixed_buttons)
        if (action == mag_game_controls_prompt_action(fixed.name)) button = fixed.button;
    for (const auto candidate : all_buttons)
        if (!button && layout(candidate) == action) button = candidate;
    if (!button) {
        // Start, Select and the D-pad have their own button in every layout. One the layout doesn't hold has no
        // key that does anything (12.6), so the game's picture is right.
        const auto* system = mag_game_controls_action(action);
        return system && system->system_channel >= 0 &&
               std::any_of(std::begin(all_buttons), std::end(all_buttons), [&](MagPadButton b) { return layout(b).has_value(); });
    }
    const bool playing = play_text(text);
    if (action == mag_game_controls_prompt_action("VSmoke")) return playing && mag_guest::SmokePictureKnown;
    ActionId usual = 0;  // the first of them on a button is its action on foot, for a HUD built before the layout is read
    for (const auto& fixed : fixed_buttons)
        if (!usual && fixed.button == *button) usual = mag_game_controls_prompt_action(fixed.name);

    // The picture's key must do the action, by itself or as one of the keys that also press it while
    // downed or seated (section 2.3).
    const auto works = [&](const std::string& key) {
        const ActionId seated = mag_guest::SeatChangeOnStance ? mag_game_controls_seated_alias(action) : 0;
        for (const ActionId id : {action, mag_game_controls_downed_alias(action), seated})
            for (const auto& bound : id ? sources.bindings(id, InputContext::OnFoot) : std::vector<ControlBinding>{})
                if (bound.control.source != InputSource::Controller && !key.empty() && sources.label(bound.control) == key) return true;
        return false;
    };
    const bool face = *button == MagPadButton::Cross || *button == MagPadButton::Circle || *button == MagPadButton::Square ||
                      *button == MagPadButton::Triangle;
    // A shoulder, stick or D-pad picture always shows the on-foot key, once the layout is known. A face
    // button's shows the keyboard pad's key in a menu: right in a prompt read while playing, but in any
    // other text only when both keys do the action.
    if (!face) return works(mag_game_prompts_gameplay_key(*button, sources));
    if (!works(bound_key(layout(*button).value_or(playing ? usual : 0), sources))) return false;
    return playing || works(sources.label({InputSource::Keyboard, mag_game_controls_pad_layout_key(*button)}));
}

std::optional<std::string> mag_game_prompts_rewrite(std::string_view text, uint32_t id, const MagGamePromptSources& sources) {
    std::string result;
    bool changed = false;
    size_t done = 0;
    for (size_t open = text.find('['); open != std::string_view::npos; open = text.find('[', open + 1)) {
        size_t close = open + 1;
        while (close < text.size() && close - open - 1 < 33 && name_char(text[close])) ++close;
        const size_t length = close - open - 1;
        if (close >= text.size() || text[close] != ']' || length == 0 || length > 32) continue;
        const std::string_view name = text.substr(open + 1, length);
        const std::string label = mag_game_prompts_label(name, sources);
        if (label.empty() || mag_game_prompts_picture_right(name, id, sources)) continue;
        result.append(text.substr(done, open - done));
        result.append("(").append(label).append(")");
        done = close + 1;
        changed = true;
    }
    if (!changed) return std::nullopt;
    result.append(text.substr(done));
    return result;
}

struct MagGamePrompts::State {
    MagGameControlsMemory memory;
    uint32_t scratch;
    MagGamePromptSources sources;
    std::mutex lock;
    unsigned next_slot = 0, traced = 0;
    // The record changed at PromptText, its original string and the scratch text written there.
    uint32_t record = 0, original = 0, written = 0;
    std::atomic<uint64_t> rewritten{0}, failures{0};

    bool read(uint32_t address, void* out, size_t size) {
        return memory.read && memory.read(memory.user, address, out, size);
    }
    bool write(uint32_t address, const void* in, size_t size) {
        return memory.write && memory.write(memory.user, address, in, size);
    }
    void fail(const char* what) {
        if (failures.fetch_add(1) == 0) std::fprintf(stderr, "[game-prompts] left a text unchanged: %s\n", what);
    }
    // Reads a NUL-terminated string of at most 1023 bytes.
    std::optional<std::string> read_string(uint32_t address) {
        std::string text;
        std::array<char, 64> chunk{};
        while (text.size() < 1024) {
            if (!read(address + uint32_t(text.size()), chunk.data(), chunk.size())) {
                // Near the end of readable memory: fall back to single bytes.
                char c = 0;
                if (!read(address + uint32_t(text.size()), &c, 1)) return std::nullopt;
                if (!c) return text;
                text.push_back(c);
                continue;
            }
            for (char c : chunk) {
                if (!c) return text;
                text.push_back(c);
            }
        }
        return std::nullopt;
    }
    void text(MagGameControlsCpu cpu) {
        std::lock_guard guard(lock);
        record = 0;
        const bool keyboard = mag_game_prompts_keyboard(sources);
        if (!keyboard && !sources.trace) return;
        const uint32_t value = uint32_t(cpu.gpr[3]);
        std::array<uint8_t, 12> head{};
        if (!read(value, head.data(), head.size())) return fail("value record unreadable");
        if (be32(head.data() + mag_guest::PromptValueKind) != MagGamePromptStringKind) return;  // not a string result
        const uint32_t pointer = be32(head.data() + mag_guest::PromptValueText);
        const auto original_text = read_string(pointer);
        if (!original_text) return fail("text unreadable");
        if (original_text->find('[') == std::string::npos) return;
        // Without an id the text counts as a menu's, which rewrites more.
        std::array<uint8_t, 4> id{};
        if (!read(value - mag_guest::PromptIdBefore, id.data(), id.size())) id = {};
        const auto next = keyboard ? mag_game_prompts_rewrite(*original_text, be32(id.data()), sources) : std::nullopt;
        if (sources.trace && traced < 400) {
            ++traced;
            char name[12];
            std::snprintf(name, sizeof name, "%08X", unsigned(be32(id.data())));
            sources.trace(std::string(keyboard ? "keyboard" : "controller") + " text " + name + " \"" + *original_text + "\"" +
                          (next ? " -> \"" + *next + "\"" : " unchanged"));
        }
        if (!next) return;
        if (next->size() + 1 > MagGamePromptSlotSize) return fail("rewritten text too long");
        const uint32_t slot = scratch + MagGamePromptSlotSize * (next_slot++ % MagGamePromptSlots);
        if (!write(slot, next->c_str(), next->size() + 1)) return fail("scratch unwritable");
        std::array<uint8_t, 4> swapped{};
        put_be32(swapped.data(), slot);
        if (!write(value + mag_guest::PromptValueText, swapped.data(), swapped.size())) return fail("value record unwritable");
        record = value, original = pointer, written = slot;
        rewritten.fetch_add(1);
    }
    void done() {
        std::lock_guard guard(lock);
        if (!record) return;
        std::array<uint8_t, 4> current{};
        if (read(record + mag_guest::PromptValueText, current.data(), current.size()) && be32(current.data()) == written) {
            put_be32(current.data(), original);
            if (!write(record + mag_guest::PromptValueText, current.data(), current.size())) fail("value record not restored");
        }
        record = 0;
    }
};

MagGamePrompts::MagGamePrompts(MagGameControlsMemory memory, uint32_t scratch, MagGamePromptSources sources)
    : state_(std::make_unique<State>()) {
    state_->memory = memory;
    state_->scratch = scratch;
    state_->sources = std::move(sources);
}
MagGamePrompts::~MagGamePrompts() = default;

void MagGamePrompts::dispatch(MagControlsHook event, MagGameControlsCpu cpu) noexcept {
    try {
        if (event == MagControlsHook::PromptText) state_->text(cpu);
        else if (event == MagControlsHook::PromptTextDone) state_->done();
    } catch (...) {
        state_->fail("internal error");
    }
}
uint64_t MagGamePrompts::rewritten() const noexcept { return state_->rewritten.load(); }
uint64_t MagGamePrompts::failures() const noexcept { return state_->failures.load(); }
