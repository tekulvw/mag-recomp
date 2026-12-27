/* Selects the guest layout table of the engine image being built (mag_game_controls_layout_*.h).
 * Each table binds its own image alone; a build for an image never falls back to another's.
 *
 * No include guard here: the selected table guards its own two parts, so the guest readers can
 * include this again with MAG_GAME_CONTROLS_LAYOUT_TABLES defined to get their tables. */
#ifndef MAG_GAME_CONTROLS_GUN_LAYOUT
#define MAG_GAME_CONTROLS_GUN_LAYOUT
#include <cstdint>
namespace mag_guest {
// Offsets from the mounted gun for one axis (2.3, 7.5). All fields are floats.
struct GunAxisLayout {
    uint32_t world, relative, low, high, speed, top, ramp, push, step, correction;
    uint32_t plain_speed, exponent, start_push, base_speed;
};
}  // namespace mag_guest
#endif

#if defined(MAG_RETAIL_V212)
#include "mag_game_controls_layout_v212.h"
#else
#include "mag_game_controls_layout_v1.h"
#endif
