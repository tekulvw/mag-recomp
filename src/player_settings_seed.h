#pragma once
/* A retail 2.12 build's first launch carries over the v1.0 player's identity (docs/player-settings.md,
 * "Where settings live"). A 2.12 build keeps its settings, account link and controls in a folder of
 * its own inside the v1.0 one; when that folder holds no settings.json yet, it is filled once from
 * the v1.0 files, which are only read:
 *
 * - portal-link.json: the account link, when it is a valid link to the official portal (the same
 *   portal issues tickets for either build's server, so the device token works for both).
 * - settings.json: the player's choices with this build's own server in place of the v1.0 one, and
 *   without the choices that belong to a v1.0 server or renderer (ports, ticket file, portal_url,
 *   anti-aliasing, edge smoothing, field of view). The rendering resolution means the same in both.
 * - controls.json: when this build's controls catalog reads it (seed_controls_readable).
 *
 * update-state.json and anything else is never copied, nothing in the v1.0 folder is written, and a
 * file the build's own folder already holds is never replaced. settings.json is written last, so a
 * seed interrupted part-way is finished by the next launch. The seeded files are written as the
 * account link is: atomically and owner-only (0600 on Linux and macOS; on Windows, in the player's
 * profile, whose access list is limited to the player).
 *
 * Plain C for the Windows supervisor; C++ for the others and the tests. */
#ifdef __cplusplus
#include <filesystem>
#include <string>

namespace mag {
// The controls catalog revision the controls code reads up to (MagGameControlsCatalogRevision in
// src/game_controls/mag_game_controls_catalog.h; tests/test_player_settings_seed.py keeps them equal).
inline constexpr unsigned seed_controls_catalog_revision = 5;

struct SettingsSeed {
    bool settings = false, link = false, controls = false;  // what was copied
    std::string note;  // one line for the launch log: what was copied, or why nothing
};

// Fill `settings_file`'s folder from the v1.0 files beside `v1_settings_file`, when `settings_file`
// does not exist yet; `server` is the server the seeded settings name (this build's own).
SettingsSeed seed_settings_from_v1(const std::filesystem::path &settings_file,
                                   const std::filesystem::path &v1_settings_file, const std::string &server);

// Whether this build's controls code can read a controls.json with these bytes: a JSON object whose
// schema_version is one the controls store reads (1 to 3) and whose catalog_revision (schema 3) is
// not newer than this build's catalog.
bool seed_controls_readable(const std::string &bytes);
}  // namespace mag

extern "C" {
#endif
#ifdef _WIN32
#include <wchar.h>
/* seed_settings_from_v1 with this build's public server (player_servers.h). Returns a bit mask of
 * what was copied: 1 settings, 2 account link, 4 controls. */
int mag_settings_seed_from_v1(const wchar_t *settings_file, const wchar_t *v1_settings_file);
#endif
#ifdef __cplusplus
}
#endif
