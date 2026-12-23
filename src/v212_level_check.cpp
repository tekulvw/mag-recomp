// Retail 2.12 level check: guest reads and what a verdict does (src/v212_level_check.h).
#include "v212_level_check.h"
#include "mag_guest_peek.h"
#include "mag_session_monitor.h"
#include "player_sign_in_refusal.h"
#include "mag_v212_level_check_profile.h"
#include <cstdio>
#include <cstdlib>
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

// Once a second, on the monitor's writer thread, never on a guest or render thread.
void look(const session::MatchView& now) {
    static V212LevelWatch watch;
    if (now.on_foot && watch.decided(now.match)) return;
    const V212LevelState state = now.on_foot ? v212_level_state(level_layout, guest_peek) : V212LevelState::Unreadable;
    if (!watch.look(now.on_foot, now.match, state)) return;
    std::fprintf(stderr, "%s\n", v212_level_line(state, now.map, now.archive).c_str());
    std::fflush(stderr);
    if (state == V212LevelState::Loaded) return;
    session::record_level_problem(now.map, now.archive, v212_level_state_name(state));
    if (const char* owned = std::getenv("MAG_PLAYER_OVERLAY_ROOT"); owned && *owned)
        leave_game_notice(owned, v212_level_notice(now.map, now.archive));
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
