#pragma once
#include "player_update.h"
namespace mag::update {
// This cache is in the desktop user's home, outside the installation and its
// game HOME.
std::filesystem::path default_update_cache(const std::string &platform);
// Archive paths use a strict portable ASCII subset, including on
// case-insensitive filesystems.
bool safe_archive_path(const std::string &path);
// Config, installed root and cache root come from the supervisor, never request
// JSON. Verifies signed cache bytes, preflights/extracts, checks exact
// inventory and provenance, then starts the frozen installer detached. The
// supervisor must exit immediately on success.
// Schema 1 remains the forward update protocol. Schema 2 names action=restore
// and binds the exact previous receipt/version plus per-installation retained
// installer reference; neither request can supply keys or an executable path.
bool launch_update(const Config &config, const std::filesystem::path &request,
                   const std::filesystem::path &install_root,
                   const std::filesystem::path &cache_root,
                   std::uint64_t current_pid, std::string &error);
} // namespace mag::update
