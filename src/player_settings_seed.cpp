// A retail 2.12 build's first launch: its own settings folder filled once from the v1.0 player's
// (player_settings_seed.h). The packaged Windows, Linux and macOS supervisors share it.
#include "player_settings_seed.h"
#include "player_portal.h"
#include "player_settings_portable.h"
#include <fstream>
#include <sstream>
#include <system_error>
#ifndef _WIN32
#include <sys/stat.h>
#endif

namespace fs = std::filesystem;

namespace {
bool present(const fs::path &path) {
    std::error_code code;
    return fs::exists(fs::symlink_status(path, code));
}

// An ordinary v1.0 file of at most `limit` bytes, read without following a link; false otherwise.
bool read_ordinary(const fs::path &path, std::size_t limit, std::string &bytes) {
    std::error_code code;
    const auto status = fs::symlink_status(path, code);
    if (code || !fs::is_regular_file(status)) return false;
    const auto size = fs::file_size(path, code);
    if (code || size > limit) return false;
    std::ifstream in(path, std::ios::binary);
    std::ostringstream buffer;
    buffer << in.rdbuf();
    if (in.bad()) return false;
    bytes = buffer.str();
    return bytes.size() == size;
}

// The build's own folder, made owner-only when this makes it (the supervisors already make it so).
bool own_folder(const fs::path &folder) {
    std::error_code code;
    if (fs::is_directory(fs::symlink_status(folder, code))) return true;
    if (!fs::create_directories(folder, code) || code) return false;
#ifndef _WIN32
    ::chmod(folder.c_str(), 0700);
#endif
    return true;
}

std::string join(const std::string &a, const std::string &b) { return a.empty() ? b : a + ", " + b; }
}  // namespace

bool mag::seed_controls_readable(const std::string &bytes) {
    portal::JsonObject o;
    if (!portal::parse_json_object(bytes, o)) return false;
    auto number = [&](const char *key, long long &out) {
        auto it = o.find(key);
        if (it == o.end() || it->second.kind != portal::JsonValue::Kind::Number || !it->second.integral) return false;
        out = it->second.integer;
        return true;
    };
    long long schema = 0, revision = 0;
    if (!number("schema_version", schema) || schema < 1 || schema > 3) return false;
    // Before schema 3 the file held no revision: the controls code upgrades it from the start.
    if (schema == 3 && (!number("catalog_revision", revision) || revision < 0 ||
                        (unsigned long long)revision > seed_controls_catalog_revision))
        return false;
    for (const char *key : {"mode", "mouse", "controller", "bindings"})
        if (o.find(key) == o.end()) return false;
    return true;
}

mag::SettingsSeed mag::seed_settings_from_v1(const fs::path &settings_file, const fs::path &v1_settings_file,
                                             const std::string &server) {
    SettingsSeed seed;
    if (present(settings_file)) return seed;  // not the first launch: never seeded again
    const fs::path folder = settings_file.parent_path(), v1 = v1_settings_file.parent_path();
    std::error_code code;
    if (folder.empty() || v1.empty() || fs::equivalent(folder, v1, code)) {
        seed.note = "not seeded: the settings folder is the v1.0 one";
        return seed;
    }
    if (!own_folder(folder)) {
        seed.note = "not seeded: cannot create the settings folder";
        return seed;
    }
    std::string error, skipped;

    // The account link: the same official portal, so the device token signs in on either server.
    const fs::path link_file = portal::link_path(settings_file), v1_link = portal::link_path(v1_settings_file);
    if (!present(link_file) && present(v1_link)) {
        portal::Link link;
        bool found = false;
        if (!portal::load_link(v1_link, link, found, error) || !found) skipped = join(skipped, "account link (damaged)");
        else if (link.portal != portal::portal_for(server, "")) skipped = join(skipped, "account link (another portal)");
        else if (portal::save_link(link_file, link, error)) seed.link = true;
        else skipped = join(skipped, "account link (" + error + ")");
    }

    // Controls: both builds read them with the same catalog; a file this build cannot read stays behind.
    const fs::path controls = folder / "controls.json", v1_controls = v1 / "controls.json";
    if (!present(controls) && present(v1_controls)) {
        std::string bytes;
        if (!read_ordinary(v1_controls, 65536, bytes) || !seed_controls_readable(bytes))
            skipped = join(skipped, "controls (not readable by this build)");
        else if (portal::write_private_file(controls, bytes, error)) seed.controls = true;
        else skipped = join(skipped, "controls (" + error + ")");
    }

    // The settings last: once they exist, this launch and every later one use the build's own files.
    if (present(v1_settings_file)) {
        std::string text;
        PortableSettings from;
        if (!read_ordinary(v1_settings_file, 65536, text) || !parse_portable_settings(text, from, error)) {
            skipped = join(skipped, "settings (damaged)");
        } else {
            PortableSettings to = from;
            to.server_address = server;  // never the v1.0 server, public or a test one
            to.tcp_port = to.udp_port = 0;
            to.ticket_file.clear();
            to.portal_url.clear();
            to.render_scale = PortableSettings{}.render_scale;
            to.anti_aliasing = PortableSettings{}.anti_aliasing;
            to.edge_smoothing = PortableSettings{}.edge_smoothing;
            to.vertical_fov_degrees = MAG_FOV_DEFAULT;
            PortableSettings checked;
            const std::string formatted = format_portable_settings(to);
            if (parse_portable_settings(formatted, checked, error) && !present(settings_file) &&
                portal::write_private_file(settings_file, formatted, error))
                seed.settings = true;
            else
                skipped = join(skipped, "settings (" + error + ")");
        }
    }

    std::string copied;
    if (seed.settings) copied = join(copied, "settings (server " + server + ")");
    if (seed.link) copied = join(copied, "account link");
    if (seed.controls) copied = join(copied, "controls");
    if (!copied.empty()) seed.note = "carried over from the v1.0 settings: " + copied;
    if (!skipped.empty()) seed.note = join(seed.note, "not carried over: " + skipped);
    return seed;
}

#ifdef _WIN32
extern "C" int mag_settings_seed_from_v1(const wchar_t *settings_file, const wchar_t *v1_settings_file) {
    try {
        const auto seed = mag::seed_settings_from_v1(settings_file, v1_settings_file, mag::portal::official_server);
        return (seed.settings ? 1 : 0) | (seed.link ? 2 : 0) | (seed.controls ? 4 : 0);
    } catch (...) {
        return 0;  // a seed that cannot finish leaves the defaults, as before
    }
}
#endif
