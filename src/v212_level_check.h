#pragma once
// Retail 2.12 level check (docs/retail-v2.12-branch.md, "Level check").
//
// A level's ground and collision data is one resource block of its archive, physics.zrb. The game
// moves the local character only while that block is loaded. When the block cannot be found or
// read, the game goes on without it, never tries again and prints nothing: the player spawns,
// looks around and fires, but never moves, never settles on the ground and never lands a jump.
//
// This check makes that visible. Once per match, after the local player is on foot, it reads the
// block's state (two guest words, read only) and writes one engine.log line. For a level without
// its ground it also hands the session summary an entry, which becomes a report
// (src/player_reports.h), and leaves the player a message for when the game closes
// (src/player_sign_in_refusal.h, leave_game_notice). It changes nothing in the game.
//
// This header is the pure part, which the tests drive with synthetic memory.
#include "v212_addon_packs.h"
#include <cstdint>
#include <functional>
#include <string>

namespace mag {
struct V212LevelGuard { uint32_t address, length; uint64_t fnv64; };
struct V212LevelLayout {
    uint32_t block_pointer_ea;  // the word that points to the level's physics block
    uint32_t status_offset;     // the block's status word
    uint32_t loaded_mask, pending_mask;
};

// Copies n guest bytes at ea into dst; false, without faulting, when they are not readable.
using V212GuestRead = std::function<bool(uint32_t ea, void* dst, uint32_t n)>;

enum class V212LevelState {
    Loaded,      // the ground is there
    Pending,     // its read is still in flight
    Failed,      // found, but the request was refused or the read failed
    Missing,     // never found in the level
    Unreadable,  // the state could not be read: nothing is claimed
};

inline V212LevelState v212_level_state(const V212LevelLayout& layout, const V212GuestRead& read) {
    auto word = [&](uint32_t ea, uint32_t& value) {
        uint8_t b[4];
        if (!read(ea, b, 4)) return false;
        value = uint32_t(b[0]) << 24 | uint32_t(b[1]) << 16 | uint32_t(b[2]) << 8 | b[3];
        return true;
    };
    uint32_t block = 0, status = 0;
    if (!word(layout.block_pointer_ea, block)) return V212LevelState::Unreadable;
    if (!block) return V212LevelState::Missing;
    if (block > UINT32_MAX - layout.status_offset || !word(block + layout.status_offset, status))
        return V212LevelState::Unreadable;
    if (status & layout.loaded_mask) return V212LevelState::Loaded;
    return status & layout.pending_mask ? V212LevelState::Pending : V212LevelState::Failed;
}

// The state's name in the session summary and the report.
inline const char* v212_level_state_name(V212LevelState state) {
    switch (state) {
    case V212LevelState::Loaded: return "loaded";
    case V212LevelState::Pending: return "still_loading";
    case V212LevelState::Failed: return "load_failed";
    case V212LevelState::Missing: return "not_found";
    case V212LevelState::Unreadable: break;
    }
    return "unreadable";
}

// Looked at once a second. The verdict of a match comes once: Loaded at the first look that finds
// the ground, a problem only after it has been missing or failed for v212_level_settle_seconds on
// foot, or still loading for v212_level_pending_seconds, so a slow load is not called damaged.
inline constexpr unsigned v212_level_settle_seconds = 10, v212_level_pending_seconds = 60;
class V212LevelWatch {
public:
    // `match` numbers the matches of this session. True when `state` is this match's verdict.
    bool look(bool on_foot, uint64_t match, V212LevelState state) {
        if (match != match_) {
            match_ = match;
            decided_ = false;
            absent_ = pending_ = 0;
        }
        // Off foot, or unreadable: not evidence. The seconds must be consecutive.
        if (decided_ || !on_foot || state == V212LevelState::Unreadable) {
            absent_ = pending_ = 0;
            return false;
        }
        if (state == V212LevelState::Loaded) return decided_ = true;
        if (state == V212LevelState::Pending) {
            absent_ = 0;
            return decided_ = ++pending_ >= v212_level_pending_seconds;
        }
        pending_ = 0;
        return decided_ = ++absent_ >= v212_level_settle_seconds;
    }
    // Nothing more to read until the next match.
    bool decided(uint64_t match) const { return decided_ && match == match_; }

private:
    uint64_t match_ = 0;
    bool decided_ = false;
    unsigned absent_ = 0, pending_ = 0;
};

// Where the level's archive came from, and so what to reinstall.
struct V212LevelSource {
    std::string where;    // "the Escalation add-on", "the 2.12 game data", "the game disc", or empty
    std::string restore;  // what the player should do
};
inline V212LevelSource v212_level_source(const std::string& archive) {
    const std::string file = archive.substr(archive.rfind('/') == std::string::npos ? 0 : archive.rfind('/') + 1);
    if (archive.rfind("/dev_hdd0/", 0) == 0) {
        for (const auto& pack : v212_addon_packs)
            for (const char* map : pack.maps)
                if (file == map)
                    return {std::string("the ") + pack.name + " add-on",
                            std::string("Reinstall the ") + pack.name + " add-on with the MAG installer, from a good copy of its PKG."};
        return {"the 2.12 game data", "Reinstall MAG with the MAG installer, from a good copy of the 2.12 update."};
    }
    if (archive.rfind("/dev_bdvd/", 0) == 0)
        return {"the game disc", "Reinstall MAG with the MAG installer, from a good copy of the game disc."};
    return {"", "Reinstall MAG with the MAG installer, from a good copy of the game."};
}

// The engine log's line. `map` and `archive` (the guest path the game opened) may be empty when the
// runtime did not report the file.
inline std::string v212_level_line(V212LevelState state, const std::string& map, const std::string& archive) {
    const std::string name = map.empty() ? "unknown level" : map;
    if (state == V212LevelState::Loaded) return "[mag-2.12] level " + name + ": ground and collision loaded";
    const char* what = state == V212LevelState::Missing ? "was not found in the level"
                       : state == V212LevelState::Pending ? "is still loading a minute after the player spawned"
                                                          : "failed to load";
    const V212LevelSource source = v212_level_source(archive);
    return "[mag-2.12] LEVEL PROBLEM in " + name + ": its ground and collision data (resource_blocks/physics.zrb) " + what +
           ", so the player cannot move or land. Level archive: " + (archive.empty() ? "unknown" : archive) +
           (source.where.empty() ? "" : " (from " + source.where + ")") +
           ". The file is probably damaged, incomplete or a different version. " + source.restore;
}

// What the player reads when the game closes.
inline std::string v212_level_notice(const std::string& map, const std::string& archive) {
    return "This map's files are damaged or incomplete, so your character could not move" +
           (map.empty() ? std::string() : " (" + map + ")") + ". " + v212_level_source(archive).restore;
}
}  // namespace mag

// Engine only, once the 2.12 image is loaded (src/v212_level_check.cpp): checks that the loaded
// image is the profiled one, then looks once a second from the session monitor's writer thread.
// Returns false, having said why and installed nothing, for any other image.
bool mag_v212_level_check_start();
