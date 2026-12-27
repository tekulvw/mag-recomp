#pragma once
#include "mag_field_of_view.h"
#include "player_servers.h"
#include <filesystem>
#include <string>
#include <utility>
#include <vector>

namespace mag {
// The player's settings on Windows and Linux (parsed in player_settings_file.cpp): the macOS settings file's connection fields,
// plus the player's online name. Other keys (for example from a macOS file) are ignored.
struct PortableSettings {
    std::string server_address = MAG_DEFAULT_SERVER_HOST;  // this build's public server (player_servers.h)
    int tcp_port = 0, udp_port = 0;
    std::string player_name;  // Required to play on a server; empty only for the game default.
    std::string ticket_file;  // Optional (UTF-8): sign in with this file's ticket (player_sign_in.h).
    std::string portal_url;   // Optional: the account portal; empty means the server's default (player_portal.h).
    // The macOS file's display mode: "windowed" or "borderless" (borderless fullscreen at the
    // desktop size). The Vulkan game window takes it at the next launch.
    std::string display_mode = "windowed";
    // The macOS file's output size (windowed client size in physical pixels; one of the sizes in
    // player_settings_text.h), and the Metal renderer's rendering scale and anti-aliasing, kept
    // as stored where the renderer has neither. Each is written only when not the default.
    int output_width = 1280, output_height = 720;
    int render_scale = 100;
    std::string anti_aliasing = "off";
    std::string edge_smoothing = "on";  // The game's own pass, independent of Metal FXAA.
    int vertical_fov_degrees = MAG_FOV_DEFAULT;  // Stored on both builds, applied only on retail 2.12.
    // Send performance and error reports (docs/player-settings.md, "Reports"). The file holds
    // "send_reports": false only when the player turned them off; no field means on.
    bool send_reports = true;
    // Check for updates when MAG starts (docs/player-settings.md, "Updates"): "check_updates": false
    // only when the player turned it off; no field means on.
    bool check_updates = true;
    // Voice chat (docs/player-settings.md, "Voice"): "off" or "ptt" (push to talk), the playback
    // volume in percent (0 to 200) and the host input device's name (UTF-8; empty: the system's).
    // Each is written only when not the default.
    std::string voice_chat = "off";
    int voice_volume = 100;
    std::string voice_input;
};
// Parse a settings file. On failure returns false and an explanation in `error`.
bool parse_portable_settings(const std::string &json, PortableSettings &settings, std::string &error);
std::string format_portable_settings(const PortableSettings &settings);
// Normalise and check one field, as the macOS settings do; false with an explanation otherwise.
bool check_server_address(std::string &host, std::string &error);
bool check_player_name(const std::string &name, std::string &error);
bool check_display_mode(const std::string &mode, std::string &error);
bool check_output_size(int width, int height, std::string &error);
bool check_render_scale(int percent, std::string &error);
bool check_anti_aliasing(const std::string &mode, std::string &error);
bool check_edge_smoothing(const std::string &mode, std::string &error);
bool check_vertical_fov(int degrees, std::string &error);
bool check_voice_chat(const std::string &mode, std::string &error);
bool check_voice_volume(int percent, std::string &error);
bool check_voice_input(const std::string &name, std::string &error);
// The MAPS TCP port a launch connects to: the setting when one is given; on this build's public
// server (player_servers.h), that server's port when it is not the game's own default
// (MAG_SERVER_MAPS_PORT_V1); otherwise 0, the game's default. A retail 2.12 build therefore
// connects to its public world on MAG_SERVER_MAPS_PORT_V212, and a v1.0 build is unchanged.
int maps_tcp_port(const std::string &server_address, int tcp_port);
// The engine environment the voice settings ask for: nothing with voice chat off; with push to
// talk MAG_VOICE_MODE=ptt, MAG_VOICE_VOLUME=<percent> and, only when a device is named,
// MAG_VOICE_INPUT=<name> (UTF-8).
std::vector<std::pair<std::string, std::string>> voice_environment(const PortableSettings &settings);
// The settings file itself: a missing file gives the defaults with `exists` false. Saving is
// atomic (a temporary file renamed over the old one).
bool load_portable_settings(const std::filesystem::path &path, PortableSettings &settings, bool &exists, std::string &error);
// The settings it replaces stay in settings.previous.json beside it.
bool save_portable_settings(const std::filesystem::path &path, const PortableSettings &settings, std::string &error);
}
