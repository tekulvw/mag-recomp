#pragma once
/* Only retail 2.12 has this smoothing pass. Retail v1.0 uses a different method. */
#ifdef MAG_RETAIL_V212
#define MAG_EDGE_SMOOTHING_SUPPORTED 1
#else
#define MAG_EDGE_SMOOTHING_SUPPORTED 0
#endif

#ifdef __cplusplus
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

namespace mag {
// The player's own choice, which the launch hooks pass on as MAG_EDGE_SMOOTHING=0. What the
// rendering resolution does to the pass is decided in apply_edge_smoothing alone.
inline bool edge_smoothing_disabled(const char *setting, bool launcher) {
    return MAG_EDGE_SMOOTHING_SUPPORTED && !launcher && setting && !strcmp(setting, "off");
}

#if MAG_EDGE_SMOOTHING_SUPPORTED
// Retail 2.12 checks this byte five times per picture, including before the job wait.
// Set it once before guest execution. A zero VM size means the full 32-bit space on Windows.
inline void disable_edge_smoothing(uint8_t *base, uint32_t vm_size) {
    constexpr uint32_t address = 0x01620300u;
    if (!base || (vm_size && address >= vm_size)) {
        fprintf(stderr, "[mag] Edge smoothing unchanged: address outside guest memory\n");
        return;
    }
    const unsigned current = base[address];
    if (current != 1) {
        fprintf(stderr, "[mag] Edge smoothing unchanged: expected 1, found %u\n", current);
        return;
    }
    base[address] = 0;
    fprintf(stderr, "[mag] Edge smoothing disabled\n");
}

// Whether this engine runs the pass, from MAG_EDGE_SMOOTHING and MAG_PLAYER_RENDER_SCALE (null
// where the engine has no rendering-resolution adapter). The pass runs on the CPU over a 1280x720
// copy of the finished world, and the game then draws that copy. Above 100% it would throw the
// added detail away again, so it is off there wherever the scale came from. Only an explicit 1
// keeps it, for comparisons; the player settings never pass 1.
// The default launch path skips even the guest range check. The messages here must not start with
// "[mag] Edge smoothing ", which session reports read as the result (src/player_reports.cpp).
inline void apply_edge_smoothing(const char *value, const char *render_scale, uint8_t *base, uint32_t vm_size) {
    const bool off = value && !strcmp(value, "0");
    const int scale = render_scale ? atoi(render_scale) : 100;
    if (scale > 100 && value && !strcmp(value, "1")) {
        fprintf(stderr, "[mag] Rendering resolution %d%% with MAG_EDGE_SMOOTHING=1: the game still smooths a 1280x720 "
                        "copy of the world, so the world stays at that resolution\n", scale);
        return;
    }
    if (!off && scale <= 100) return;
    if (!off)
        fprintf(stderr, "[mag] Rendering resolution %d%%: turning off the game's edge smoothing, which would reduce "
                        "the picture to 1280x720 again\n", scale);
    disable_edge_smoothing(base, vm_size);
}
#else
inline void apply_edge_smoothing(const char *, const char *, uint8_t *, uint32_t) {}
#endif
}  // namespace mag
#endif
