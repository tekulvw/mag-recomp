#pragma once
#include <filesystem>
#include <functional>
#include <string>
#include <vector>

namespace mag {
// np_ticket: the portal ticket profile (player_sign_in.h). Both phases then keep the game's NP
// ticket setting on, so the engine requests a ticket as the launcher does; otherwise the
// community no-ticket profile turns it off.
// engine_phase: the launcher phase just built the overlay, so its address stands without a lookup.
struct ServerChoice {
    std::string server_address; int tcp_port = 0, udp_port = 0; bool np_ticket = false, engine_phase = false;
};
enum class OverlayStatus { NotNeeded, Ready, ArchiveError, LookupFailed, Error };
// message: why it failed or, when Ready, what the log should say about the server's address ("" for nothing).
struct OverlayResult { OverlayStatus status; std::filesystem::path root; std::string message; };
// The IPv4 addresses a host name has now; none when the lookup fails.
using ServerLookup = std::function<std::vector<std::string>(const std::string &host)>;
std::vector<std::string> look_up_ipv4(const std::string &host);

// The portable counterpart of the macOS server overlay. With a server chosen, builds (or reuses)
// <owned_root>/overlay: a folder with the game root's layout that holds the disc settings archive and, when installed, its game-data counterpart,
// rewritten so the retail settings member (identified by expected_member_sha256) ends with the
// connection override. Unrelated installed archive members are preserved. Reuse checks both outputs and the installed source.
// The runtime reads those private files instead of the game root
// (PS3_VFS_OVERLAY, docs/player-settings.md), so the game files are never mirrored or changed.
// The game gets an IPv4 address, not the name. A server's address can change, so a name is looked up
// at every launch: an overlay with another address is rebuilt. When the lookup fails, gives
// no address a server can have, or takes over five seconds, the address of the last launch on that
// server is used, if there was one.
// Ready returns the overlay folder in root; NotNeeded (no server) returns an empty root.
// ArchiveError means the game's own archive is missing, unreadable or not the retail version.
// LookupFailed means the server's name has no address now, after a few tries (player_server_lookup.h),
// and there is none from an earlier launch.
OverlayResult create_server_overlay(const std::filesystem::path &source_root, const std::filesystem::path &owned_root,
                                    const ServerChoice &choice, const std::string &expected_member_sha256,
                                    const ServerLookup &lookup = look_up_ipv4);

// Earlier versions kept a whole view of the game folder in <owned_root>/vfs: real folders, hard
// links to the game files and the rewritten archive (and .vfs-* stages a stopped launch left).
// Removes each such tree once every file in it is shown to be the game file at the same place
// under source_root (a hard link), the view's own archive, or a file with no other name (what the
// game wrote into the view, or a copy); anything else (a symbolic link, a link to some other file,
// the game folder itself) leaves that tree in place. Returns what it did for the log, or "" when
// there was no old view.
std::string remove_legacy_server_view(const std::filesystem::path &source_root, const std::filesystem::path &owned_root);

// The Lua appended to the retail settings member for this server (shared with tests).
std::string server_override_text(const std::string &ipv4, int tcp_port, int udp_port, bool np_ticket = false);
}
