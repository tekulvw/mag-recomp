// Exercise the registered callbacks with the real adapter and settings service, without a VM.
#include "mag_extension.h"
#include "mag_game_controls_catalog.h"
#include "mag_game_controls_prompts.h"
#include "mag_game_controls_push_to_talk.h"
#include "mag_session_monitor.h"
#include <cassert>
#include <iostream>
#include <string_view>

void mag_session_set_phase(MagSessionPhase) {}
void mag_session_match_ended() {}
void mag_game_prompts_set_layout(std::span<const mag::ActionId, MagGamePromptChannels>) {}
bool mag_game_prompts_hook(MagControlsHook, ppu_context*) noexcept { return false; }

int main(int argc, char** argv) try {
    using namespace mag;
    assert(argc == 2);
    const std::string_view scenario = argv[1];
    const bool custom = scenario == "custom";
    const auto* callbacks = mag_extension();
    callbacks->prepare("");
    callbacks->start("");
    int held, focused;
    assert(mag_game_controls_push_to_talk(&held, &focused));
    const auto talk = mag_controls_action_bindings(MagGameControlsPushToTalk, InputContext::OnFoot);
    if (custom) {
        assert(talk.empty());  // The player explicitly unbound it.
        assert(mag_controls_current_policy().mode == InputMode::KBM);
    } else {
        assert(talk.size() == 1 && talk.front().control.code == 14);
        assert(mag_controls_current_policy().mode == InputMode::Auto);
    }
    // Startup recovery must not hide a bad profile from the settings window.
    bool refused = false;
    try {
        const auto draft = mag_controls_settings_load();
        assert(draft.mode == mag_controls_current_policy().mode);
    } catch (const std::exception&) {
        refused = true;
    }
    assert(refused == (scenario == "damaged"));
    callbacks->stop();
    return 0;
} catch (const std::exception& e) {
    std::cerr << e.what() << '\n';
    return 1;
}
