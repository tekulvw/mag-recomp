// Retail 2.12 level check: guest reads and what a verdict does (src/v212_level_check.h).
#include "v212_level_check.h"
#include "mag_guest_peek.h"
#include "mag_session_monitor.h"
#include "player_sign_in_refusal.h"
#include "mag_v212_level_check_profile.h"
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <system_error>
#include <vector>

namespace {
using namespace mag;

bool guards_match() {
    for (const auto& guard : level_guards) {
        std::vector<uint8_t> bytes(guard.length);
        if (!guest_peek(guard.address, bytes.data(), guard.length)) return false;
        uint64_t hash = UINT64_C(14695981039346656037);
        for (uint8_t byte : bytes) hash = (hash ^ byte) * UINT64_C(1099511628211);
        if (hash != guard.fnv64) return false;
    }
    return true;
}

// This client's build, set by CMake (CMakeLists.txt).
#ifndef MAG_CLIENT_VERSION
#define MAG_CLIENT_VERSION "unknown"
#endif
#ifndef MAG_CLIENT_COMMIT
#define MAG_CLIENT_COMMIT "unknown"
#endif

V212LevelContext context(const session::MatchView& now) {
    V212LevelContext c;
    c.map = now.map;
    c.archive = now.archive;
    c.level_open_s = now.level_open_s;
    c.on_foot_s = now.on_foot_s;
    c.level_loads = now.level_loads;
    c.version = MAG_CLIENT_VERSION;
    c.commit = MAG_CLIENT_COMMIT;
    const auto file = v212_level_host_file(now.archive, std::getenv("PS3_VFS_ROOT"), std::getenv("PS3_HDD0_ROOT"));
    std::error_code error;
    const auto bytes = file.empty() ? 0 : std::filesystem::file_size(file, error);
    if (!file.empty() && !error) c.archive_bytes = int64_t(bytes);
    return c;
}

// Once a second, on the monitor's writer thread, never on a guest or render thread.
void look(const session::MatchView& now) {
    static V212LevelWatch watch;
    static V212LevelCameraWatch camera;
    static const V212GuestRead read = guest_peek;
    static const V212LevelReader reader(level_layout, read);
    if (now.on_foot && watch.done(now.match)) return;
    // Off foot, only the grid: how its camera started, as the level loaded.
    V212LevelProbe probe;
    if (now.on_foot) probe = reader.probe();
    else probe.grid = reader.grid();
    camera.look(now.on_foot, now.match, now.level_loads, now.level_open_s, probe.grid);
    const V212LevelVerdict verdict = watch.look(now.on_foot, now.match, probe);
    if (!verdict.status && !verdict.problem && !verdict.late) return;
    V212LevelContext c = context(now);
    c.camera = camera.camera();
    const char* owned = std::getenv("MAG_PLAYER_OVERLAY_ROOT");
    if (owned && !*owned) owned = nullptr;
    if (verdict.status) std::fprintf(stderr, "%s\n", v212_level_status_line(probe, c).c_str());
    if (verdict.problem) {
        std::fprintf(stderr, "%s\n", v212_level_problem_line(probe, c).c_str());
        session::LevelProblem problem;
        problem.map = c.map;
        problem.problem = v212_level_state_name(probe.state);
        // The report names the client's version itself; the commit is only here.
        for (const auto& fact : v212_level_facts(probe, c)) problem.facts.push_back({fact.key, fact.value, fact.text});
        session::record_level_problem(problem);
        if (owned) leave_game_notice(owned, v212_level_notice(probe.state, c));
    }
    if (verdict.late) {
        std::fprintf(stderr, "%s\n", v212_level_late_line(c).c_str());
        if (watch.problem()) {  // the player could move after all
            session::record_level_ready_late();
            if (owned) clear_game_notice(owned);
        }
    }
    std::fflush(stderr);
}
}  // namespace

bool mag_v212_level_check_start() {
    if (!guards_match()) {
        std::fprintf(stderr, "[mag-2.12] level check off: the loaded image is not the profiled 2.12 engine\n");
        return false;
    }
    session::set_second_hook(look);
    return true;
}
