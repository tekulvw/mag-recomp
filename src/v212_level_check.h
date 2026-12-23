#pragma once
// Retail 2.12 level check (docs/retail-v2.12-branch.md, "Level check").
//
// The game moves the local character only while the level's ground is ready: the level's ground and
// collision block (physics.zrb in its archive) is loaded, and the collision grid's cell under the
// character is active. When either is missing the game says nothing and never tries again: the
// player spawns, looks around and fires, but never moves, never settles on the ground and never
// lands a jump. A damaged level file can do this. So can the game's own logic with good files: a
// request it refuses, or a grid that stops following the camera, which it does for good once the
// camera position it kept is not a number (NaN).
//
// Once a second, this reads the same state (read only). Each match gets one engine.log line with
// the raw evidence, also when all is well. A player on foot who cannot move also gets a problem
// line, an entry in the session summary, which makes a report (src/player_reports.h), and a message
// when the game closes (src/player_sign_in_refusal.h, leave_game_notice). It changes nothing in
// the game.
//
// To add evidence: read it in V212LevelReader::probe() into V212LevelProbe, and name it in
// v212_level_facts(). It then appears in the log lines, the summary and the report.
//
// This header is the pure part, which the tests drive with synthetic memory.
#include "v212_addon_packs.h"
#include <array>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <functional>
#include <string>
#include <vector>

namespace mag {
struct V212LevelGuard { uint32_t address, length; uint64_t fnv64; };
struct V212LevelLayout {
    uint32_t block_pointer_ea;  // the word that points to the level's physics block
    uint32_t status_offset;     // the block's status word
    uint32_t loaded_mask, pending_mask;
    // The one request for that block: accepted (a byte), how often it was asked for, and the memory
    // budget it is checked against.
    uint32_t request_accepted_ea, request_count_ea, budget_used_ea, budget_limit_ea;
    // The collision grid: the camera position it last followed, whether it ever did (a byte), and
    // its cells: square, `side` cells of `cell_size` a side.
    uint32_t grid_pointer_ea, camera_x, camera_z, started;
    uint32_t origin_x, origin_z, cell_size, side, cells, cell_stride, cell_active;
    // The local character, by the object manager's handle and the handle table, then its physics
    // body's position: the one the game asks the grid about.
    uint32_t actor_handle_ea, actor_table_ea, actor_table_entries;
    std::array<uint32_t, 2> actor_vtables;
    uint32_t body;
    std::array<uint32_t, 2> body_path;
    uint32_t position;  // x, y and z
};

// Copies n guest bytes at ea into dst; false, without faulting, when they are not readable.
using V212GuestRead = std::function<bool(uint32_t ea, void* dst, uint32_t n)>;

enum class V212LevelState {
    Ready,         // the ground is loaded, and active under the player
    CellInactive,  // the block is loaded, but the cell under the player is not active
    CameraNaN,     // the same, and the grid's camera position is NaN, so it stays so
    Pending,       // the block's read is still in flight
    Skipped,       // asked for while an earlier level's request still counted: nothing was loaded
    Refused,       // the block was found, but the request for it was refused at the start
    Failed,        // the request was accepted, but the block did not load
    Missing,       // the block was never found in the level
    Unreadable,    // something was not readable or not plausible: nothing is claimed
};
// Not the level file's doing, as far as the state says.
inline bool v212_level_file_blameless(V212LevelState s) {
    return s == V212LevelState::CellInactive || s == V212LevelState::CameraNaN || s == V212LevelState::Skipped || s == V212LevelState::Refused;
}

// The collision grid's camera, at one look.
struct V212LevelGrid {
    bool read = false;  // the pointer was read; with a grid, so were the fields
    uint32_t pointer = 0;
    float camera_x = 0, camera_z = 0;
    uint8_t started = 0;
    bool nan() const { return pointer && (std::isnan(camera_x) || std::isnan(camera_z)); }
};

// One look at the state, with the raw words behind it.
struct V212LevelProbe {
    V212LevelState state = V212LevelState::Unreadable;
    bool block_read = false;  // the block's words below were read
    uint32_t block = 0, status = 0;
    uint8_t request_accepted = 0;
    uint32_t request_count = 0, budget_used = 0, budget_limit = 0;
    V212LevelGrid grid;
    bool placed = false;      // the player's position was read
    std::array<float, 3> position{};
    int64_t cell = -1;        // the cell under the player; -1 when not read
    uint32_t cell_value = 0;  // the word the game tests
};

// Every read is bounded and every value checked: the guest runs meanwhile, and may free or reuse
// any of this between two reads.
class V212LevelReader {
public:
    V212LevelReader(const V212LevelLayout& layout, const V212GuestRead& read) : l_(layout), read_(read) {}

    // The grid alone: also read off foot, while the level loads.
    V212LevelGrid grid() const {
        V212LevelGrid g;
        uint32_t x = 0, z = 0;
        if (!word(l_.grid_pointer_ea, g.pointer)) return {};
        if (g.pointer) {
            if (!plausible(g.pointer) || !word(uint64_t(g.pointer) + l_.camera_x, x) || !word(uint64_t(g.pointer) + l_.camera_z, z) ||
                !bytes(uint64_t(g.pointer) + l_.started, &g.started, 1))
                return {};
            std::memcpy(&g.camera_x, &x, 4);
            std::memcpy(&g.camera_z, &z, 4);
        }
        g.read = true;
        return g;
    }

    V212LevelProbe probe() const {
        V212LevelProbe p;
        p.grid = grid();
        p.block_read = word(l_.block_pointer_ea, p.block) && (!p.block || (plausible(p.block) && word(uint64_t(p.block) + l_.status_offset, p.status))) &&
                       bytes(l_.request_accepted_ea, &p.request_accepted, 1) && word(l_.request_count_ea, p.request_count) &&
                       word(l_.budget_used_ea, p.budget_used) && word(l_.budget_limit_ea, p.budget_limit);
        p.placed = position(p.position);
        if (!p.block_read || !p.grid.read || !p.placed) return p;
        if (!p.block || !(p.status & l_.loaded_mask)) {
            p.state = p.block && p.status & l_.pending_mask ? V212LevelState::Pending
                      : p.request_count > 1                 ? V212LevelState::Skipped
                      : !p.block                            ? V212LevelState::Missing
                      : !p.request_accepted                 ? V212LevelState::Refused
                                                            : V212LevelState::Failed;
            return p;
        }
        if (!p.grid.pointer) {  // the game then asks only for the block
            p.state = V212LevelState::Ready;
            return p;
        }
        if (!cell(p)) return p;
        p.state = p.cell_value ? V212LevelState::Ready : p.grid.nan() ? V212LevelState::CameraNaN : V212LevelState::CellInactive;
        return p;
    }

private:
    static bool plausible(uint32_t pointer) { return pointer >= 0x10000 && !(pointer & 3); }
    bool bytes(uint64_t ea, void* out, uint32_t n) const { return ea && ea <= UINT32_MAX - n && read_(uint32_t(ea), out, n); }
    bool word(uint64_t ea, uint32_t& value) const {
        uint8_t b[4];
        if (!bytes(ea, b, 4)) return false;
        value = uint32_t(b[0]) << 24 | uint32_t(b[1]) << 16 | uint32_t(b[2]) << 8 | b[3];
        return true;
    }
    bool pointer(uint64_t ea, uint32_t& value) const { return word(ea, value) && plausible(value); }
    bool real(uint64_t ea, float& value) const {
        uint32_t bits = 0;
        if (!word(ea, bits)) return false;
        std::memcpy(&value, &bits, 4);
        return std::isfinite(value);
    }
    // The local character's physics body, whose position the game asks the grid about.
    bool position(std::array<float, 3>& at) const {
        uint32_t handle = 0, table = 0, actor = 0, own = 0, vtable = 0, body = 0;
        if (!word(l_.actor_handle_ea, handle) || !(handle >> 16) || !pointer(l_.actor_table_ea, table) ||
            !pointer(uint64_t(table) + l_.actor_table_entries + 4ull * (handle >> 16), actor) || !word(uint64_t(actor) + 4, own) ||
            own != handle || !word(actor, vtable) || (vtable != l_.actor_vtables[0] && vtable != l_.actor_vtables[1]) ||
            !pointer(uint64_t(actor) + l_.body, body))
            return false;
        for (uint32_t step : l_.body_path)
            if (!pointer(uint64_t(body) + step, body)) return false;
        for (uint32_t i = 0; i < 3; ++i)
            if (!real(uint64_t(body) + l_.position + 4 * i, at[i])) return false;
        return true;
    }
    bool cell(V212LevelProbe& p) const {
        const uint64_t grid = p.grid.pointer;
        float origin_x = 0, origin_z = 0, size = 0;
        uint32_t side = 0, cells = 0;
        if (!real(grid + l_.origin_x, origin_x) || !real(grid + l_.origin_z, origin_z) || !real(grid + l_.cell_size, size) || !(size > 0) ||
            !word(grid + l_.side, side) || !side || side > 1024 || !pointer(grid + l_.cells, cells))
            return false;
        // As the game does it: single precision, towards zero, and clamped to the grid's edges.
        auto along = [&](float at, float origin) {
            const float steps = (at + origin) / size;
            return !(steps > 0) ? 0u : steps >= float(side - 1) ? side - 1 : uint32_t(steps);
        };
        const uint32_t index = along(p.position[2], origin_z) * side + along(p.position[0], origin_x);
        if (!word(uint64_t(cells) + uint64_t(index) * l_.cell_stride + l_.cell_active, p.cell_value)) return false;
        p.cell = index;
        return true;
    }
    const V212LevelLayout& l_;
    const V212GuestRead& read_;
};

// The state's name in the log lines, the session summary and the report.
inline const char* v212_level_state_name(V212LevelState state) {
    switch (state) {
    case V212LevelState::Ready: return "ready";
    case V212LevelState::CellInactive: return "cell_inactive";
    case V212LevelState::CameraNaN: return "nan_camera";
    case V212LevelState::Pending: return "still_loading";
    case V212LevelState::Skipped: return "request_skipped";
    case V212LevelState::Refused: return "request_refused";
    case V212LevelState::Failed: return "load_failed";
    case V212LevelState::Missing: return "not_found";
    case V212LevelState::Unreadable: break;
    }
    return "unreadable";
}

// The grid's camera over one level: at the first look that found the new level's grid, at the
// player's first look on foot, and how often it was NaN. Looks are a second apart, off foot too.
struct V212LevelCamera {
    V212LevelGrid first, spawn;
    double first_s = -1;       // when `first` was taken, in seconds after the level was opened
    unsigned nan_looks = 0;
};
class V212LevelCameraWatch {
public:
    void look(bool on_foot, uint64_t match, uint64_t level_loads, double level_open_s, const V212LevelGrid& grid) {
        if (match != match_ || level_loads != loads_) {
            match_ = match;
            loads_ = level_loads;
            camera_ = {};
            stale_ = previous_;  // still the last level's grid, until it goes or another takes its place
        }
        if (!grid.read) return;
        previous_ = grid.pointer;
        if (grid.pointer != stale_) stale_ = 0;
        if (!grid.pointer || (!on_foot && (!loads_ || stale_))) return;
        if (!camera_.first.pointer) {
            camera_.first = grid;
            camera_.first_s = level_open_s;
        }
        if (on_foot && !camera_.spawn.pointer) camera_.spawn = grid;
        camera_.nan_looks += grid.nan();
    }
    const V212LevelCamera& camera() const { return camera_; }

private:
    uint64_t match_ = 0, loads_ = 0;
    uint32_t previous_ = 0, stale_ = 0;
    V212LevelCamera camera_;
};

// What each look on foot decides. The status line comes once a match: at the first look that finds
// the ground ready, or after v212_level_settle_seconds without it. The problem comes once the
// player has also been in one place for that long, which a player who can move rarely is. After
// either, the looking goes on, for ground that is ready after all.
inline constexpr unsigned v212_level_settle_seconds = 10;
inline constexpr float v212_level_still_distance = 0.1f;
struct V212LevelVerdict { bool status = false, problem = false, late = false; };
class V212LevelWatch {
public:
    // `match` numbers the matches of this session.
    V212LevelVerdict look(bool on_foot, uint64_t match, const V212LevelProbe& p) {
        V212LevelVerdict verdict;
        if (match != match_) {
            *this = {};
            match_ = match;
        }
        if (done_) return verdict;
        if (!on_foot) {  // the seconds must be consecutive
            waiting_ = still_ = unreadable_ = 0;
            return verdict;
        }
        if (p.state == V212LevelState::Unreadable) {
            waiting_ = still_ = 0;
            if (++unreadable_ > v212_level_settle_seconds) done_ = verdict.status = true;  // says so once, and stops
            return verdict;
        }
        unreadable_ = 0;
        if (p.state == V212LevelState::Ready) {
            done_ = true;
            (told_ ? verdict.late : verdict.status) = true;
            return verdict;
        }
        const bool moved = !waiting_ || std::fabs(p.position[0] - from_[0]) > v212_level_still_distance ||
                           std::fabs(p.position[1] - from_[1]) > v212_level_still_distance ||
                           std::fabs(p.position[2] - from_[2]) > v212_level_still_distance;
        if (moved) {
            from_ = p.position;
            still_ = 0;
        } else {
            ++still_;
        }
        if (++waiting_ > v212_level_settle_seconds && !told_) told_ = verdict.status = true;
        if (still_ >= v212_level_settle_seconds && !problem_) problem_ = verdict.problem = true;
        return verdict;
    }
    // Nothing more to read until the next match.
    bool done(uint64_t match) const { return done_ && match == match_; }
    // Whether this match had a problem.
    bool problem() const { return problem_; }

private:
    uint64_t match_ = 0;
    bool done_ = false, told_ = false, problem_ = false;
    unsigned waiting_ = 0, still_ = 0, unreadable_ = 0;
    std::array<float, 3> from_{};
};

// What a reader of the log needs besides the guest state. Times are seconds, below 0 when unknown.
struct V212LevelContext {
    std::string map, archive;        // empty when the runtime did not report the file
    int64_t archive_bytes = -1;      // its size on disk, -1 when it could not be read
    double level_open_s = -1;        // since the level's archive was first opened for this load
    double on_foot_s = -1;           // since the player was first on foot in this match
    uint64_t level_loads = 0;        // level loads since the engine started, this one included
    std::string version, commit;     // this client's build
    V212LevelCamera camera;
};

// The add-on pack a level's archive came with, and its known-good size (src/v212_addon_packs.h).
// Only the add-on packs' maps are listed: for any other file, the disc's included, no size is known.
struct V212LevelOrigin {
    const V212AddonPack* pack = nullptr;
    uint64_t bytes = 0;
};
inline V212LevelOrigin v212_level_origin(const std::string& archive) {
    if (archive.rfind("/dev_hdd0/", 0) != 0) return {};
    const std::string file = archive.substr(archive.rfind('/') + 1);
    for (const auto& pack : v212_addon_packs)
        for (size_t i = 0; i < pack.maps.size(); ++i)
            if (file == pack.maps[i]) return {&pack, pack.map_bytes[i]};
    return {};
}
// What to reinstall: the add-on pack the level came with, or MAG.
inline std::string v212_level_product(const std::string& archive) {
    const V212LevelOrigin origin = v212_level_origin(archive);
    return origin.pack ? std::string("the ") + origin.pack->name + " add-on" : "MAG";
}
// Whether the file itself is wrong: the ground did not load, and the archive on disk is not the size
// of the original. An unlisted file or an unknown size is not evidence.
inline bool v212_level_file_damaged(V212LevelState state, const V212LevelContext& c) {
    const V212LevelOrigin origin = v212_level_origin(c.archive);
    const bool missing = state == V212LevelState::Missing || state == V212LevelState::Failed || state == V212LevelState::Pending ||
                         state == V212LevelState::Refused || state == V212LevelState::Skipped;
    return missing && origin.pack && c.archive_bytes >= 0 && uint64_t(c.archive_bytes) != origin.bytes;
}

// One piece of evidence: `value` is a JSON number or boolean as it stands, or text.
struct V212LevelFact { std::string key, value; bool text; };
inline std::vector<V212LevelFact> v212_level_facts(const V212LevelProbe& p, const V212LevelContext& c) {
    std::vector<V212LevelFact> facts;
    auto text = [&](const std::string& key, const std::string& value) { facts.push_back({key, value, true}); };
    auto flag = [&](const std::string& key, bool value) { facts.push_back({key, value ? "true" : "false", false}); };
    auto count = [&](const std::string& key, uint64_t value) { facts.push_back({key, std::to_string(value), false}); };
    auto seconds = [&](const std::string& key, double value) { if (value >= 0) count(key, uint64_t(value)); };
    auto hex = [&](const std::string& key, uint32_t value) {
        char s[11];
        std::snprintf(s, sizeof s, "0x%08x", unsigned(value));
        text(key, s);
    };
    auto camera = [&](const std::string& when, const V212LevelGrid& g) {
        if (!g.pointer) {
            text(when + "_camera", "none");
            return;
        }
        auto axis = [](float v) {
            char s[64];
            std::snprintf(s, sizeof s, "%.1f", double(v));
            return std::isnan(v) ? std::string("nan") : std::string(s);
        };
        text(when + "_camera", axis(g.camera_x) + "," + axis(g.camera_z));
        flag(when + "_camera_nan", g.nan());
        count(when + "_grid_started", g.started);
    };
    if (p.block_read) {
        flag("block_null", !p.block);
        if (p.block) hex("block_status", p.status);
        count("request_accepted", p.request_accepted);
        count("request_count", p.request_count);
        count("budget_used", p.budget_used);
        count("budget_limit", p.budget_limit);
    } else {
        text("block", "unreadable");
    }
    if (p.grid.read) hex("grid", p.grid.pointer);
    else text("grid", "unreadable");
    // The camera twice: as the level started, and as the player spawned.
    seconds("first_look_s", c.camera.first_s);
    camera("first", c.camera.first);
    camera("spawn", c.camera.spawn);
    count("camera_nan_looks", c.camera.nan_looks);
    if (p.cell >= 0) {
        count("cell", uint64_t(p.cell));
        count("cell_active", p.cell_value);
    } else if (!p.placed) {
        text("position", "unreadable");
    }
    text("archive", c.archive.empty() ? "unknown" : c.archive);
    if (c.archive_bytes >= 0) count("archive_bytes", uint64_t(c.archive_bytes));
    if (const V212LevelOrigin origin = v212_level_origin(c.archive); origin.pack) count("archive_expected_bytes", origin.bytes);
    if (v212_level_file_damaged(p.state, c)) flag("file_damaged", true);
    seconds("level_open_s", c.level_open_s);
    seconds("on_foot_s", c.on_foot_s);
    if (c.level_loads) {
        flag("first_level", c.level_loads == 1);
        count("level_loads", c.level_loads);
    }
    text("source_commit", c.commit.empty() ? "unknown" : c.commit);
    return facts;
}

// The host file of a guest path the game opened, or empty for one outside both drives.
inline std::filesystem::path v212_level_host_file(const std::string& archive, const char* disc_root, const char* hdd_root) {
    for (const auto& [prefix, root] : {std::pair<std::string, const char*>{"/dev_bdvd/", disc_root}, {"/dev_hdd0/", hdd_root}})
        if (root && *root && archive.rfind(prefix, 0) == 0 && archive.find("..") == std::string::npos)
            return std::filesystem::path(root) / archive.substr(prefix.size());
    return {};
}

// Reinstalling comes first when the file is wrong, last when it may be, and not at all otherwise.
inline std::string v212_level_advice(V212LevelState state, const V212LevelContext& c) {
    if (v212_level_file_damaged(state, c))
        return "This map's files are damaged or incomplete: reinstall " + v212_level_product(c.archive) + " from a good copy of its PKG.";
    if (v212_level_file_blameless(state)) return "Leave the match and join again, or restart MAG.";
    return "Leave the match and join again; restarting MAG may help. If it keeps happening on this map, reinstall " +
           v212_level_product(c.archive) + ".";
}

// The engine log's lines: the match's status, the problem, and ground that was ready after all.
inline std::string v212_level_name(const V212LevelContext& c) { return c.map.empty() ? "unknown level" : c.map; }
inline std::string v212_level_evidence(const V212LevelProbe& p, const V212LevelContext& c) {
    std::string line;
    for (const auto& fact : v212_level_facts(p, c)) line += " " + fact.key + "=" + fact.value;
    return line + " version=" + (c.version.empty() ? "unknown" : c.version);
}
inline std::string v212_level_status_line(const V212LevelProbe& p, const V212LevelContext& c) {
    return "[mag-2.12] level " + v212_level_name(c) + ": ground=" + v212_level_state_name(p.state) + v212_level_evidence(p, c);
}
inline std::string v212_level_problem_line(const V212LevelProbe& p, const V212LevelContext& c) {
    const char* what = "its ground and collision data (resource_blocks/physics.zrb) did not load";
    switch (p.state) {
    case V212LevelState::Missing: what = "its ground and collision data (resource_blocks/physics.zrb) was not found"; break;
    case V212LevelState::Pending: what = "its ground and collision data (resource_blocks/physics.zrb) is still loading"; break;
    case V212LevelState::Refused: what = "the game refused to load its ground and collision data (resource_blocks/physics.zrb)"; break;
    case V212LevelState::Skipped: what = "the game did not ask again for its ground and collision data (resource_blocks/physics.zrb)"; break;
    case V212LevelState::CellInactive: what = "its ground is loaded, but the collision grid cell under the player is not active"; break;
    case V212LevelState::CameraNaN:
        what = "its ground is loaded, but the collision grid stopped following the camera (NaN camera), so the cell under the player "
               "is not active";
        break;
    default: break;
    }
    return "[mag-2.12] LEVEL PROBLEM in " + v212_level_name(c) + ": " + what + ". The player is on foot and has not moved for " +
           std::to_string(v212_level_settle_seconds) + " s. " + v212_level_advice(p.state, c) +
           " Evidence: problem=" + v212_level_state_name(p.state) + v212_level_evidence(p, c);
}
inline std::string v212_level_late_line(const V212LevelContext& c) {
    std::string line = "[mag-2.12] level " + v212_level_name(c) + ": ground=ready LATE";
    if (c.on_foot_s >= 0) line += " on_foot_s=" + std::to_string(int64_t(c.on_foot_s));
    if (c.level_open_s >= 0) line += " level_open_s=" + std::to_string(int64_t(c.level_open_s));
    return line;
}

// What the player reads when the game closes.
inline std::string v212_level_notice(V212LevelState state, const V212LevelContext& c) {
    return "MAG couldn't load the ground for this map" + (c.map.empty() ? std::string() : " (" + c.map + ")") +
           ", so your character couldn't move. " + v212_level_advice(state, c);
}
}  // namespace mag

// Engine only, once the 2.12 image is loaded (src/v212_level_check.cpp): checks that the loaded
// image is the profiled one, then looks once a second from the session monitor's writer thread.
// Returns false, having said why and installed nothing, for any other image.
bool mag_v212_level_check_start();
