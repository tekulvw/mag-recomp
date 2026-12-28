// Synthetic driver for the portable player settings, overlay, decoder and digest.
#include "player_settings_text.h"
#include "player_inflate.h"
#include "player_settings_form.h"
#include "player_settings_portable.h"
#include "player_settings_runtime.h"
#include "player_server_overlay_portable.h"
#include "player_server_lookup.h"
#include "player_sha256.h"
#include "player_sign_in.h"
#include <chrono>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <iterator>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

// The settings window (player_settings_session.cpp) is not part of this driver: a stand-in reports
// when the launch would open it, and may play the player saving a file.
extern "C" int mag_player_settings_setup_wanted(int settings_exist) {
    const char *skip = std::getenv("MAG_SKIP_SETUP");  // as player_settings_session.cpp reads it
    return !(skip && *skip && std::string(skip) != "0") && !settings_exist;
}
extern "C" int mag_player_settings_setup(void) {
    std::cerr << "[driver] settings window opened\n";
    const char *saved = std::getenv("MAG_TEST_WINDOW_SAVES");
    if (!saved) return 0;
    std::ofstream(std::getenv("MAG_PLAYER_SETTINGS_PATH")) << saved;
    return 1;
}

static std::vector<uint8_t> load(const char *path) {
    std::ifstream in(path, std::ios::binary);
    return {std::istreambuf_iterator<char>(in), {}};
}

int main(int argc, char **argv) {
    if (argc < 2) return 2;
    std::string mode = argv[1];
    if (mode == "inflate" && argc == 4) {  // inflate <zlib file> <expected size>: decoded bytes on stdout
        auto in = load(argv[2]); std::vector<uint8_t> out(std::stoul(argv[3]));
        if (!mag::zlib_decode(in.data(), in.size(), out.data(), out.size())) return 1;
        std::cout.write(reinterpret_cast<const char *>(out.data()), std::streamsize(out.size()));
        return 0;
    }
    if (mode == "sha256" && argc == 3) { auto in = load(argv[2]); std::cout << mag::sha256_hex(in.data(), in.size()) << '\n'; return 0; }
    if (mode == "parse" && argc == 3) {
        auto in = load(argv[2]); mag::PortableSettings settings; std::string error;
        if (!mag::parse_portable_settings(std::string(in.begin(), in.end()), settings, error)) { std::cerr << error << '\n'; return 1; }
        std::cout << mag::format_portable_settings(settings); return 0;
    }
    if (mode == "overlay" && (argc == 6 || argc == 7)) {  // overlay <vfs> <owned> <server> <member sha> [ticket]
        const bool ticket = argc == 7 && std::string(argv[6]) == "ticket";
        // MAG_TEST_LOOKUP: a made-up resolver's answer, addresses separated by spaces ("" fails the lookup).
        const char *answer = std::getenv("MAG_TEST_LOOKUP");
        // MAG_TEST_LOOKUP_SECONDS: how long it takes.
        const char *seconds = std::getenv("MAG_TEST_LOOKUP_SECONDS");
        const mag::ServerLookup made_up = [answer, wait = seconds ? std::atoi(seconds) : 0](const std::string &host) {
            std::cerr << "[driver] lookup " << host << '\n';
            std::this_thread::sleep_for(std::chrono::seconds(wait));
            std::istringstream in(answer); return std::vector<std::string>(std::istream_iterator<std::string>(in), {});
        };
        auto result = mag::create_server_overlay(argv[2], argv[3], {argv[4], 54321, 0, ticket, std::getenv("MAG_TEST_ENGINE") != nullptr},
                                                 argv[5], answer ? made_up : mag::ServerLookup(mag::look_up_ipv4));
        std::cout << int(result.status) << '\n' << result.root.string() << '\n' << result.message << '\n';
        return result.status == mag::OverlayStatus::Ready || result.status == mag::OverlayStatus::NotNeeded ? 0 : 1;
    }
    if (mode == "lookup" && argc == 4) {  // lookup <failures before an answer> <ms each try takes>: a made-up resolver and clock
        int failures = std::atoi(argv[2]), tries = 0;
        const std::chrono::milliseconds each(std::atoi(argv[3]));
        std::chrono::steady_clock::time_point clock{};
        try {
            const std::string address = mag::look_up_server("play.example.org",
                [&]() -> std::string { ++tries; clock += each; return failures-- > 0 ? "" : "192.0.2.7"; },
                [&](std::chrono::milliseconds t) { std::cout << "wait " << t.count() << '\n'; clock += t; }, [&] { return clock; });
            std::cout << address << " after " << tries << '\n';
        } catch (const mag::ServerLookupFailed &failure) { std::cout << failure.what() << "\nfailed after " << tries << '\n'; }
        return 0;
    }
    if (mode == "legacy" && argc == 4) {  // legacy <vfs> <owned>: remove an earlier version's whole view
        std::cout << mag::remove_legacy_server_view(argv[2], argv[3]) << '\n';
        return 0;
    }
    if (mode == "sign-in" && argc == 4) {  // sign-in <player name> <ticket file or "">: the server profile
        for (const auto &[name, value] : mag::server_sign_in_environment(argv[2], argv[3])) std::cout << name << '=' << value << '\n';
        return 0;
    }
    if (mode == "voice-environment" && argc == 3) {  // voice-environment <settings file>: what the engine gets
        auto in = load(argv[2]); mag::PortableSettings settings; std::string error;
        if (!mag::parse_portable_settings(std::string(in.begin(), in.end()), settings, error)) { std::cerr << error << '\n'; return 1; }
        for (const auto &[name, value] : mag::voice_environment(settings)) std::cout << name << '=' << value << '\n';
        return 0;
    }
    if (mode == "form" && (argc == 3 || argc == 6)) {
        // form <settings file> [voice_chat index, voice_volume step or "keep", voice_input]: the window's
        // form loads the file and shows the voice fields; with edits, its Apply writes the draft.
        mag::SettingsForm form; std::string error;
        const bool loaded = mag::settings_form_load(argv[2], form, error);
        std::cout << "loaded=" << loaded << " voice_chat=" << form.voice_chat << " voice_volume=" << form.voice_volume
                  << " step=" << mag::settings_form_voice_volume_step(form) << " voice_input=" << form.voice_input
                  << " dirty=" << mag::settings_form_general_dirty(form) << '\n';
        if (argc == 3) return loaded ? 0 : 1;
        form.voice_chat = std::atoi(argv[3]);
        if (std::string(argv[4]) != "keep") mag::settings_form_set_voice_volume_step(form, std::atoi(argv[4]));
        form.voice_input = argv[5];
        mag::PortableSettings draft;
        if (!mag::settings_form_general_draft(form, draft, error)) { std::cerr << error << '\n'; return 3; }
        std::cout << "dirty=" << mag::settings_form_general_dirty(form) << '\n';
        if (!mag::settings_form_apply_general(argv[2], form, draft, error)) { std::cerr << error << '\n'; return 4; }
        std::cout << "voice_chat=" << form.voice_chat << " voice_volume=" << form.voice_volume << " voice_input=" << form.voice_input
                  << " dirty=" << mag::settings_form_general_dirty(form) << '\n';
        return 0;
    }
    if (mode == "edge-form" && (argc == 3 || argc == 4)) {
        mag::SettingsForm form; std::string error;
        const bool loaded = mag::settings_form_load(argv[2], form, error);
        auto show = [&] { std::cout << form.edge_smoothing << " dirty=" << mag::settings_form_general_dirty(form) << '\n'; };
        show();
        if (!loaded || argc == 3) return loaded ? 0 : 1;
        form.edge_smoothing = std::atoi(argv[3]);
        show();
        mag::settings_form_discard(form);
        show();
        form.edge_smoothing = std::atoi(argv[3]);
        if (!mag::settings_form_save(argv[2], form, error)) { std::cerr << error << '\n'; return 2; }
        show();
        return 0;
    }
    if (mode == "saved-status") {
        std::cout << MAG_SETTINGS_STATUS_SAVED << '\n' << MAG_SETTINGS_STATUS_SAVED_NO_AA << '\n'
                  << MAG_SETTINGS_STATUS_SAVED_NO_SCALE << '\n';
        return 0;
    }
    if (mode == "fov-hints") {
        // SDL uses 8px glyphs, 12px group padding on each side and a 16px gap.
        std::cout << MAG_SETTINGS_FOV_HINT << '\n' << MAG_SETTINGS_FOV_HINT_SHORT << '\n'
                  << (MAG_SETTINGS_WIDTH - 2 * MAG_SETTINGS_MARGIN - 24 - MAG_SETTINGS_CONTROL_WIDTH - 16) / 8 << '\n';
        return 0;
    }
    if (mode == "edge-row") {
        std::cout << MAG_EDGE_SMOOTHING_SUPPORTED << ' ' << MAG_SETTINGS_EDGE_SMOOTHING_HINT << '\n'
                  << MAG_SETTINGS_SCALE_HINT << '\n';
        return 0;
    }
    if (mode == "edge-byte" && argc == 4) {
        // Synthetic flat VM. Leave a sentinel on either side of the verified retail 2.12 address.
        constexpr uint32_t address = 0x01620300u;
        std::vector<uint8_t> vm(address + 2, 42);
        vm[address] = uint8_t(std::atoi(argv[2]));
        const std::string bounds = argv[3];
        uint32_t size = bounds == "full" ? 0 : bounds == "short" ? address : address + 1;
        mag::apply_edge_smoothing(std::getenv("MAG_EDGE_SMOOTHING"), std::getenv("MAG_PLAYER_RENDER_SCALE"),
                                  bounds == "null" ? nullptr : vm.data(), size);
        std::cout << int(vm[address]) << '\n';
        return vm[address - 1] == 42 && vm[address + 1] == 42 ? 0 : 1;
    }
    if (mode == "fov-form" && argc == 4) {
        mag::SettingsForm form; std::string error;
        if (!mag::settings_form_load(argv[2], form, error)) { std::cerr << error << '\n'; return 1; }
        auto show = [&] { std::cout << form.fov << " dirty=" << mag::settings_form_general_dirty(form) << '\n'; };
        show();
        form.fov = std::atoi(argv[3]);
        show();
        mag::settings_form_discard(form);
        show();
        form.fov = std::atoi(argv[3]);
        mag::PortableSettings draft;
        if (!mag::settings_form_general_draft(form, draft, error) || mag::settings_form_display_changed(form.saved, draft))
            return 2;
        if (!mag::settings_form_save(argv[2], form, error)) { std::cerr << error << '\n'; return 3; }
        show();
        return 0;
    }
    if (mode == "prepare") {
        int result = mag_player_settings_prepare();
        for (const char *name : {"PS3_VFS_ROOT", "PS3_VFS_OVERLAY", "PS3_HDD0_ROOT", "PS3_HDD0_OVERLAY", "PS3_NET_ONLINE", "MAG_SERVER_ADDRESS", "MAG_LOCAL_NO_TICKET", "PS3_NP_ONLINE_ID", "PS3RECOMP_OSK_INITIAL_TEXT", "MAG_LOCAL_ACCOUNT_NAME",
                                 "PS3RECOMP_NP_LOCAL_TICKET", "PS3RECOMP_NP_TICKET_FILE", "PS3RECOMP_VK_FULLSCREEN",
                                 "MAG_PLAYER_OUTPUT_SIZE", "MAG_PLAYER_RENDER_SCALE", "MAG_EDGE_SMOOTHING", "MAG_VERTICAL_FOV_DEGREES", "MAG_VOICE_MODE", "MAG_VOICE_VOLUME",
                                 "MAG_VOICE_INPUT", "MAG_VOICE_TEST_TONE", "MAG_VOICE_TRACE"}) {
            const char *value = std::getenv(name);
            std::cout << name << '=' << (value ? value : "") << '\n';
        }
        return result == 1 ? 0 : 10 + result;
    }
    return 2;
}
