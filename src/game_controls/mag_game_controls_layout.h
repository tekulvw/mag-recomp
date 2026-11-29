/* Selects the guest layout table of the engine image being built (mag_game_controls_layout_*.h).
 * Each table binds its own image alone; a build for an image never falls back to another's.
 *
 * No include guard here: the selected table guards its own two parts, so the guest readers can
 * include this again with MAG_GAME_CONTROLS_LAYOUT_TABLES defined to get their tables. */
#if defined(MAG_RETAIL_V212)
#include "mag_game_controls_layout_v212.h"
#else
#include "mag_game_controls_layout_v1.h"
#endif
