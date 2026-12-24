// When the picture prompts read their labels again (docs/native-controls.md, 12.5 "Switching"), and what one
// call costs the renderer's thread. Synthetic inputs; the input engine and the tables are the real ones.
#include "mag_game_controls_catalog.h"
#include "mag_game_controls_icons.h"
#include "mag_game_controls_shapes.h"
#include "player_prompt_labels.h"
#include <chrono>
#include <iostream>
#include <random>
#include <stdexcept>

using namespace mag;
namespace {
using Watch = MagGamePromptWatch;
void require(bool ok, const char* why) { if (!ok) throw std::runtime_error(why); }

// The runtime's sources, with the adapter's signals as plain values.
struct Player {
    bool pad_live = false;
    uint32_t system = 0, element = 0;
    std::array<ActionId, MagGamePromptChannels> layout{};
    unsigned labels_read = 0;
    MagGamePromptSources sources{};

    Player() {
        const auto act = [](const char* name) { return mag_game_controls_prompt_action(name); };
        layout = {0xA5BC1361u, 0x8C2ADBA2u, 0xEAB2ACF1u, 0x3D898BBFu, act("ChangeStance"), act("Jump"), act("Reload"), act("Action"),
                  act("AimHold"), act("SwapNextSec"), act("Fire"), act("SwapNextPri"), 0x163AAB24u, act("CommandScreen"), act("Sprint"), 0xDB59E9A9u};
        mag_controls_configure(mag_game_controls_default_profile());
        mag_controls_note_keyboard_mouse();
        mag_game_prompts_set_layout(layout);
        sources.last_device = mag_controls_last_device;
        sources.policy = mag_controls_current_policy;
        sources.bindings = mag_controls_action_bindings;
        sources.label = mag_prompt_label;
        sources.keyboard_pad_live = [this] { return pad_live; };
        sources.system_button_bound = [this](unsigned channel) { return (system >> channel & 1) != 0; };
        sources.layout = mag_game_prompts_layout;
        sources.element_button = [this](unsigned channel) { return (element >> channel & 1) != 0; };
        sources.revision = mag_controls_profile_revision;
    }
    std::vector<std::optional<MagPromptIconLabels>> labels() const {
        std::vector<std::optional<MagPromptIconLabels>> out;
        const bool keys = mag_game_prompts_keyboard(sources);
        for (const auto& icon : mag_game_prompts_icon_identities()) out.push_back(keys ? mag_game_prompts_icon_labels(icon, sources) : std::nullopt);
        for (const auto& shape : mag_game_prompts_shape_identities()) out.push_back(keys ? mag_game_prompts_shape_labels(shape, sources) : std::nullopt);
        return out;
    }
    void rebind(ActionId action, uint32_t usage, InputMode mode = InputMode::Auto) {
        auto profile = mag_game_controls_default_profile();
        profile.mode = mode;
        for (auto& b : profile.bindings) if (b.action == action && b.control.source != InputSource::Controller) b.control = {InputSource::Keyboard, usage};
        mag_controls_configure(profile);
    }
};

void timing() {
    Player p;
    Watch watch;
    const auto due = [&](uint64_t now) { return watch.due(mag_game_prompts_inputs(p.sources), now); };
    require(due(1000) && !due(1000) && !due(2000), "the first call, and then none while nothing changes");
    require(!due(1000 + Watch::AgainNs - 1) && due(1000 + Watch::AgainNs) && !due(1001 + Watch::AgainNs), "again after a while, for the keyboard layout");
    uint64_t now = 2000 + Watch::AgainNs;
    const auto once = [&](const char* what) { require(due(now) && !due(now) && !due(now + 1), what); };
    watch.retry();
    once("labels that could not be taken over");
    mag_controls_note_controller({}, true);
    once("a controller press");
    p.pad_live = true, p.system = 1, p.element = 1u << 8;
    require(!due(now), "a controller player's pictures depend on nothing else");
    mag_controls_note_keyboard_mouse();
    once("a key press");
    p.pad_live = false;
    once("out of the menu");
    p.system = 1u << 12;
    once("Start answered from the profile");
    p.element = 0;
    once("a HUD element lets its buttons go");
    p.layout[10] = 0;
    mag_game_prompts_set_layout(p.layout);
    once("another controller layout");
    mag_game_prompts_set_layout(p.layout);
    require(!due(now), "the same layout reported again");
    p.rebind(mag_game_controls_prompt_action("Jump"), 17);
    once("a rebinding");
    p.rebind(mag_game_controls_prompt_action("Jump"), 17, InputMode::Controller);
    once("the profile's mode");
}

// Whatever happens, no label is out of date while the watch says there is nothing to read.
void never_stale() {
    Player p;
    Watch watch;
    std::mt19937 random(7);
    const char* actions[] = {"Fire", "AimHold", "Jump", "Action", "Reload", "MoveForward", "VSmoke"};
    std::vector<std::optional<MagPromptIconLabels>> shown;
    unsigned read = 0, changed = 0;
    for (int step = 0; step < 4000; ++step) {
        switch (random() % 24) {
        case 0: mag_controls_note_controller({}, true); break;
        case 1: case 2: mag_controls_note_keyboard_mouse(); break;
        case 3: p.pad_live = !p.pad_live; break;
        case 4: p.system ^= 1u << random() % 16; break;
        case 5: p.element ^= 1u << (8 + random() % 4); break;
        case 6: std::swap(p.layout[random() % 16], p.layout[random() % 16]), mag_game_prompts_set_layout(p.layout); break;
        case 7: p.rebind(mag_game_controls_prompt_action(actions[random() % 7]), 89 + random() % 9, random() % 8 ? InputMode::Auto : InputMode::KBM); break;
        default: break;
        }
        const auto now = p.labels();
        if (watch.due(mag_game_prompts_inputs(p.sources), 1)) ++read, changed += shown != now, shown = now;
        require(shown == now, "a label is out of date");
    }
    require(changed > 200 && read < 1800, "labels changed, and most calls read none");
}

// One second of a match: 45 pictures, the renderer's thread awake 15 times for each.
void cost() {
    Player p;
    MagPromptIconSources pictures;
    pictures.keyboard = [&] { return mag_game_prompts_keyboard(p.sources); };
    pictures.labels = [&](const MagPromptIconIdentity& icon) { return ++p.labels_read, mag_game_prompts_icon_labels(icon, p.sources); };
    MagGamePromptIcons icons(pictures);
    MagPromptShapeSources movies;
    movies.keyboard = pictures.keyboard;
    movies.labels = [&](const MagPromptShapeIdentity& shape) { return ++p.labels_read, mag_game_prompts_shape_labels(shape, p.sources); };
    MagGamePromptShapes shapes(MagGameControlsMemory{}, 0, movies);
    icons.refresh(), shapes.refresh();
    constexpr unsigned Pictures = 45, Calls = 15, Total = Pictures * Calls;
    for (const bool menu : {false, true}) {
        p.pad_live = menu;
        double us[2];
        unsigned labels[2], reads = 0;
        for (const bool watched : {false, true}) {
            Watch watch;
            p.labels_read = 0;
            const auto start = std::chrono::steady_clock::now();
            for (unsigned i = 0; i < Total; ++i) {
                if (watched && !watch.due(mag_game_prompts_inputs(p.sources), uint64_t(i) * 1'000'000'000 / Total)) continue;
                reads += watched;
                shapes.refresh(), icons.refresh();
            }
            us[watched] = std::chrono::duration<double, std::micro>(std::chrono::steady_clock::now() - start).count() / Pictures;
            labels[watched] = p.labels_read;
        }
        std::cout << (menu ? "menu" : "match") << ": " << us[0] << " us a picture reading every time (" << labels[0] / Total << " labels a call), "
                  << us[1] << " us with the watch (" << reads << " of " << Total << " calls read)\n";
        require(reads == 4 && labels[1] * 100 < labels[0], "the labels are read four times a second");
    }
}
}  // namespace

int main(int argc, char** argv) {
    try {
        const std::string which = argc > 1 ? argv[1] : "";
        if (which == "timing") timing();
        else if (which == "stale") never_stale();
        else if (which == "cost") cost();
        else throw std::runtime_error("unknown case");
    } catch (const std::exception& e) { std::cerr << "FAIL: " << e.what() << '\n'; return 1; }
    return 0;
}
