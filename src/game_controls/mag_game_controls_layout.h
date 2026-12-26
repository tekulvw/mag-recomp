/* Selects the guest layout table of the engine image being built (mag_game_controls_layout_*.h).
 * Each table binds its own image alone; a build for an image never falls back to another's.
 *
 * No include guard here: the selected table guards its own two parts, so the guest readers can
 * include this again with MAG_GAME_CONTROLS_LAYOUT_TABLES defined to get their tables. */
#ifndef MAG_GAME_CONTROLS_WEAPON_TUNING
#define MAG_GAME_CONTROLS_WEAPON_TUNING
namespace mag_guest {
// Section 7.5. A measured square-law response or a linear payment with a threshold lift.
struct WeaponSeatTuning {
    double max_carry;
    double yaw_degrees_per_second{}, pitch_degrees_per_second{}, rise_seconds{};
    double stick_seconds_per_radian{}, lift_margin{};
    constexpr bool square_law() const { return rise_seconds > 0; }
};
}  // namespace mag_guest
#endif

#if defined(MAG_RETAIL_V212)
#include "mag_game_controls_layout_v212.h"
#else
#include "mag_game_controls_layout_v1.h"
#endif
