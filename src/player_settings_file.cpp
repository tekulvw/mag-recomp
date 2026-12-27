// The player's settings file on Windows and Linux (player_settings_portable.h): parsing, checks
// and formatting, without I/O. The game and the packaged supervisors share it.
#include "player_settings_portable.h"
#include "player_portal.h"
#include "player_settings_text.h"
#include "player_sign_in.h"
#include <cctype>
#include <sstream>
#include <string>
#include <utility>
#include <vector>

namespace {
std::string quoted(const std::string &value) {
    std::string out = "\"";
    for (char c : value) { if (c == '"' || c == '\\') out += '\\'; out += c; }
    return out + "\"";
}
}

bool mag::check_server_address(std::string &host, std::string &error) {
    size_t a = host.find_first_not_of(" \t\r\n"), b = host.find_last_not_of(" \t\r\n");
    host = a == std::string::npos ? std::string() : host.substr(a, b - a + 1);
    for (auto &c : host) c = char(std::tolower((unsigned char)c));
    if (host.size() > 253) { error = "The server address is too long."; return false; }
    if (host.empty()) return true;
    bool numeric = true;
    for (char c : host) {
        if (!(std::isalnum((unsigned char)c) || c == '-' || c == '.')) { error = "Use a hostname or IPv4 address, without a URL, path or port."; return false; }
        if (!std::isdigit((unsigned char)c) && c != '.') numeric = false;
    }
    if (numeric) {
        int parts = 0; std::stringstream in(host); std::string part;
        while (std::getline(in, part, '.')) {
            if (part.empty() || part.size() > 3 || std::stoi(part) > 255) { error = "Enter a valid IPv4 address."; return false; }
            ++parts;
        }
        if (parts != 4 || host.back() == '.') { error = "Enter a valid IPv4 address."; return false; }
        return true;
    }
    std::stringstream in(host); std::string label; size_t labels = 0;
    while (std::getline(in, label, '.')) {
        if (label.empty() || label.size() > 63 || label.front() == '-' || label.back() == '-') { error = "Enter a valid server hostname."; return false; }
        ++labels;
    }
    if (!labels || host.back() == '.') { error = "Enter a valid server hostname."; return false; }
    return true;
}

bool mag::check_player_name(const std::string &name, std::string &error) {
    if (name.empty()) return true;
    bool ok = name.size() >= 3 && name.size() <= 15 && std::isalpha((unsigned char)name[0]);
    for (char c : name) ok = ok && (std::isalnum((unsigned char)c) || c == '-' || c == '_');
    if (!ok) error = MAG_SETTINGS_NAME_RULE;
    return ok;
}

bool mag::check_display_mode(const std::string &mode, std::string &error) {
    if (mode == "windowed" || mode == "borderless") return true;
    error = "The display mode must be \"windowed\" or \"borderless\".";
    return false;
}

bool mag::check_output_size(int width, int height, std::string &error) {
    for (int i = 0; i < MAG_SETTINGS_OUTPUT_SIZES; ++i)
        if (width == mag_settings_output_widths[i] && height == mag_settings_output_heights[i]) return true;
    error = "Choose a supported output size.";
    return false;
}

bool mag::check_render_scale(int percent, std::string &error) {
    for (int i = 0; i < MAG_SETTINGS_RENDER_SCALES; ++i)
        if (percent == mag_settings_render_scales[i]) return true;
    error = "Choose a supported rendering resolution.";
    return false;
}

bool mag::check_anti_aliasing(const std::string &mode, std::string &error) {
    if (mode == "off" || mode == "fxaa") return true;
    error = "Choose Off or FXAA for anti-aliasing.";
    return false;
}

bool mag::check_edge_smoothing(const std::string &mode, std::string &error) {
    if (mode == "on" || mode == "off") return true;
    error = "Choose On or Off for edge smoothing.";
    return false;
}

bool mag::check_vertical_fov(int degrees, std::string &error) {
    if (degrees >= MAG_FOV_DEFAULT && degrees <= MAG_FOV_MAX) return true;
    error = MAG_SETTINGS_FOV_RULE;
    return false;
}

bool mag::check_voice_chat(const std::string &mode, std::string &error) {
    for (int i = 0; i < MAG_SETTINGS_VOICE_MODES; ++i)
        if (mode == mag_settings_voice_values[i]) return true;
    error = "Choose Off or Push to talk for voice chat.";
    return false;
}

bool mag::check_voice_volume(int percent, std::string &error) {
    if (percent >= 0 && percent <= MAG_SETTINGS_VOICE_VOLUME_MAX) return true;
    error = "The voice volume must be a whole percentage from 0 to 200.";
    return false;
}

bool mag::check_voice_input(const std::string &name, std::string &error) {
    // UTF-8 without control characters: it is shown in the window and passed to the engine as is.
    bool ok = name.size() <= MAG_SETTINGS_VOICE_INPUT_LIMIT;
    for (size_t i = 0; ok && i < name.size();) {
        const unsigned char c = (unsigned char)name[i];
        const size_t length = c < 0x80 ? 1 : (c & 0xE0) == 0xC0 ? 2 : (c & 0xF0) == 0xE0 ? 3 : (c & 0xF8) == 0xF0 ? 4 : 0;
        ok = length && i + length <= name.size() && c >= 0x20 && c != 0x7F && !(c >= 0xC0 && c < 0xC2) && c < 0xF5;
        for (size_t k = 1; ok && k < length; ++k) ok = ((unsigned char)name[i + k] & 0xC0) == 0x80;
        if (ok && c == 0xC2) ok = (unsigned char)name[i + 1] >= 0xA0;  // U+0080 to U+009F are control characters too
        i += length ? length : 1;
    }
    if (!ok) error = MAG_SETTINGS_VOICE_INPUT_RULE;
    return ok;
}

int mag::maps_tcp_port(const std::string &server_address, int tcp_port) {
    if (tcp_port) return tcp_port;  // the player's own port always wins
    std::string host = server_address, ignored;
    check_server_address(host, ignored);  // compare as the settings store it: trimmed, lowercase
    if (host == MAG_DEFAULT_SERVER_HOST && MAG_DEFAULT_SERVER_MAPS_PORT != MAG_SERVER_MAPS_PORT_V1)
        return MAG_DEFAULT_SERVER_MAPS_PORT;
    return 0;  // any other server, or the v1.0 world: the game's own default
}

std::vector<std::pair<std::string, std::string>> mag::voice_environment(const PortableSettings &settings) {
    std::vector<std::pair<std::string, std::string>> out;
    if (settings.voice_chat != "ptt") return out;
    out.emplace_back("MAG_VOICE_MODE", "ptt");
    out.emplace_back("MAG_VOICE_VOLUME", std::to_string(settings.voice_volume));
    if (!settings.voice_input.empty()) out.emplace_back("MAG_VOICE_INPUT", settings.voice_input);
    return out;
}

bool mag::parse_portable_settings(const std::string &json, PortableSettings &settings, std::string &error) {
    // Check the entire document, including nested values in options from newer versions.
    // Only known settings enter the launch snapshot or a subsequent save.
    using Kind = portal::JsonValue::Kind;
    portal::JsonObject values;
    if (!portal::parse_json_object(json, values)) {
        error = "Malformed settings. Expected a JSON object with no duplicate keys.";
        return false;
    }
    PortableSettings parsed;
    auto text = [&](const char *key, std::string &target) {
        auto it = values.find(key);
        if (it == values.end()) return true;
        if (it->second.kind != Kind::String) { error = std::string("Setting \"") + key + "\" must be text."; return false; }
        target = it->second.text; return true;
    };
    auto port = [&](const char *key, int &target) {
        auto it = values.find(key);
        if (it == values.end()) return true;
        if (!it->second.integral || it->second.integer < 0 || it->second.integer > 65535) {
            error = "Ports must be between 1 and 65535, or 0 for the game default."; return false;
        }
        target = int(it->second.integer); return true;
    };
    auto number = [&](const char *key, int &target) {
        auto it = values.find(key);
        if (it == values.end()) return true;
        if (!it->second.integral || it->second.integer < 0 || it->second.integer > 100000) {
            error = std::string("Setting \"") + key + "\" must be a whole number."; return false;
        }
        target = int(it->second.integer); return true;
    };
    auto flag = [&](const char *key, bool &target) {
        auto it = values.find(key);
        if (it == values.end()) return true;
        if (it->second.kind != Kind::Bool) { error = std::string("Setting \"") + key + "\" must be true or false."; return false; }
        target = it->second.boolean; return true;
    };
    auto version = values.find("schema_version");
    if (version != values.end() && (!version->second.integral || version->second.integer != 1)) { error = "This settings version is not supported."; return false; }
    if (!text("server_address", parsed.server_address) || !text("player_name", parsed.player_name) ||
        !port("tcp_port", parsed.tcp_port) || !port("udp_port", parsed.udp_port) ||
        !text("ticket_file", parsed.ticket_file) || !text("portal_url", parsed.portal_url) ||
        !text("display_mode", parsed.display_mode) || !number("output_width", parsed.output_width) ||
        !number("output_height", parsed.output_height) || !number("render_scale", parsed.render_scale) ||
        !text("anti_aliasing", parsed.anti_aliasing) || !text("edge_smoothing", parsed.edge_smoothing) ||
        !number("vertical_fov_degrees", parsed.vertical_fov_degrees) ||
        !flag("send_reports", parsed.send_reports) || !flag("check_updates", parsed.check_updates) ||
        !text("voice_chat", parsed.voice_chat) || !number("voice_volume", parsed.voice_volume) ||
        !text("voice_input", parsed.voice_input))
        return false;
    if (!check_server_address(parsed.server_address, error) || !check_player_name(parsed.player_name, error) ||
        !check_ticket_file(parsed.ticket_file, error) || !mag::portal::check_portal_url(parsed.portal_url, error) ||
        !check_display_mode(parsed.display_mode, error) || !check_output_size(parsed.output_width, parsed.output_height, error) ||
        !check_render_scale(parsed.render_scale, error) || !check_anti_aliasing(parsed.anti_aliasing, error) ||
        !check_edge_smoothing(parsed.edge_smoothing, error) ||
        !check_vertical_fov(parsed.vertical_fov_degrees, error) ||
        !check_voice_chat(parsed.voice_chat, error) || !check_voice_volume(parsed.voice_volume, error) ||
        !check_voice_input(parsed.voice_input, error))
        return false;
    settings = parsed;
    return true;
}

std::string mag::format_portable_settings(const PortableSettings &s) {
    return "{\n  \"schema_version\": 1,\n  \"server_address\": " + quoted(s.server_address) +
           ",\n  \"tcp_port\": " + std::to_string(s.tcp_port) + ",\n  \"udp_port\": " + std::to_string(s.udp_port) +
           ",\n  \"player_name\": " + quoted(s.player_name) +
           (s.ticket_file.empty() ? std::string() : ",\n  \"ticket_file\": " + quoted(s.ticket_file)) +
           (s.portal_url.empty() ? std::string() : ",\n  \"portal_url\": " + quoted(s.portal_url)) +
           (s.display_mode == "windowed" ? std::string() : ",\n  \"display_mode\": " + quoted(s.display_mode)) +
           (s.output_width == 1280 && s.output_height == 720 ? std::string()
                : ",\n  \"output_width\": " + std::to_string(s.output_width) + ",\n  \"output_height\": " + std::to_string(s.output_height)) +
           (s.render_scale == 100 ? std::string() : ",\n  \"render_scale\": " + std::to_string(s.render_scale)) +
           (s.anti_aliasing == "off" ? std::string() : ",\n  \"anti_aliasing\": " + quoted(s.anti_aliasing)) +
           (s.edge_smoothing == "on" ? std::string() : ",\n  \"edge_smoothing\": " + quoted(s.edge_smoothing)) +
           (s.vertical_fov_degrees == MAG_FOV_DEFAULT ? std::string() : ",\n  \"vertical_fov_degrees\": " + std::to_string(s.vertical_fov_degrees)) +
           (s.send_reports ? std::string() : ",\n  \"send_reports\": false") +
           (s.check_updates ? std::string() : ",\n  \"check_updates\": false") +
           (s.voice_chat == "off" ? std::string() : ",\n  \"voice_chat\": " + quoted(s.voice_chat)) +
           (s.voice_volume == 100 ? std::string() : ",\n  \"voice_volume\": " + std::to_string(s.voice_volume)) +
           (s.voice_input.empty() ? std::string() : ",\n  \"voice_input\": " + quoted(s.voice_input)) + "\n}\n";
}

