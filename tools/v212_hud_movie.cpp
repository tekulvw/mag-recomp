// Retail 2.12 measurement only. See docs/v212-hud-movie.md.
#include <charconv>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>

namespace {
unsigned interval() {
    const char* value = std::getenv("MAG_HUD_MOVIE_SKIP");
    if (!value) return 0;
    unsigned n = 0;
    const char* end = value + std::strlen(value);
    const auto result = std::from_chars(value, end, n);
    if (result.ec == std::errc{} && result.ptr == end) return n;
    std::fprintf(stderr, "[hud-movie] invalid MAG_HUD_MOVIE_SKIP, disabled\n");
    return 0;
}

struct State {
    unsigned long long picture, drawn, skipped;
    unsigned phase;
    bool armed, seen, skip;
};
thread_local State state{};

bool armed() {
    static const char* path = std::getenv("MAG_HUD_MOVIE_ARM");
    if (!path || !*path) return false;
    std::error_code error;
    return std::filesystem::is_regular_file(path, error);
}
} // namespace

extern const unsigned mag_hud_interval = interval();

void mag_hud_picture() {
    ++state.picture;
    state.seen = false;
    state.armed = armed();
    if (!state.armed) {
        state.phase = 0;
        return;
    }
    state.skip = ++state.phase == mag_hud_interval;
    if (state.skip) state.phase = 0;
}

bool mag_hud_skip() {
    if (!state.armed) return false;
    if (!state.seen) {
        state.seen = true;
        if (state.skip) ++state.skipped;
        else ++state.drawn;
        std::fprintf(stderr, "[hud-movie] picture=%llu skip=%u drawn=%llu skipped=%llu\n",
                     state.picture, unsigned(state.skip), state.drawn, state.skipped);
    }
    return state.skip;
}
