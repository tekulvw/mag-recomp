/* Selects the guest layout table of the engine image being built (mag_game_controls_layout_*.h).
 * Only the retail v1.0 table exists. A build for another image must not fall back to it: its
 * addresses and offsets bind the v1.0 image alone.
 *
 * No include guard here: the selected table guards its own two parts, so the guest readers can
 * include this again with MAG_GAME_CONTROLS_LAYOUT_TABLES defined to get their tables. */
#if defined(MAG_RETAIL_V212)
#error "The game controls adapter has no qualified retail 2.12 guest layout yet"
#else
#include "mag_game_controls_layout_v1.h"
#endif
