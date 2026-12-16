/* Per-target guest identities of the configuration lifetime and Shadow view-corner observers.
 *
 * Each retail target has its own table, selected by MAG_RETAIL_V212 at compile time, with no
 * fallback between images. The values are identities (TOC values, TOC-relative slots, return
 * addresses) and data-structure offsets needed to read guest memory; they never describe
 * behaviour. A zero offset marks a fact that is not yet qualified on that target: the observer
 * that needs it declines. The 2.12 values and their evidence are in
 * docs/render-frontend/retail-v2.12.md; the seams that call these observers are pinned by
 * tools/render_hooks (v1.0) and tools/v212_render_hooks.py (2.12). */
#pragma once
#include <cstdint>

struct MagRenderFrontendSeams {
    // Slots, relative to r2 at the configuration init and shutdown entries, holding the
    // address of the Shadow configuration manager's state word and of the manager.
    int64_t config_state_slot, config_manager_slot;
    // r2 at the view-corner helper, and the return address of its only call.
    uint64_t engine_toc, helper_return;
    // Slots relative to engine_toc that name the manager and the state word again, and the
    // slot of the 0.5 constant the helper reads.
    int64_t engine_manager_slot, engine_state_slot, engine_half_slot;
    // Manager: its three parameters and its 14 corner vectors (the helper's output).
    uint64_t manager_parameters, manager_corners;
    // View: its 4x4 pose and the two scalars the helper reads.
    uint64_t view_pose, view_scalar_a, view_scalar_b;
    // State word value of an initialized manager.
    uint32_t state_initialized;
};

constexpr MagRenderFrontendSeams mag_render_frontend_seams_v1{
    0x4448, 0x444c,
    0x1b94d70, 0xd15794,
    -0x2858, -0x285c, -0x2490,
    0x1504, 0x15b0,
    0x10, 0x60, 0xa24,
    2,
};

// Retail 2.12: one TOC for the configuration manager and the renderer. The corner block is
// not qualified yet (a field block moved by 0x10 after the parameters; probably 0x15c0), so the
// corner comparison declines.
constexpr MagRenderFrontendSeams mag_render_frontend_seams_v212{
    -0x2324, -0x2320,
    0x15eca10, 0x1bbd30,
    -0x2320, -0x2324, 0x2140,
    0x1504, 0,
    0x10, 0x60, 0xa24,
    2,
};

#if defined(MAG_RETAIL_V212) && MAG_RETAIL_V212
inline constexpr const MagRenderFrontendSeams& mag_render_frontend_seams = mag_render_frontend_seams_v212;
#else
inline constexpr const MagRenderFrontendSeams& mag_render_frontend_seams = mag_render_frontend_seams_v1;
#endif

static_assert(mag_render_frontend_seams_v1.manager_corners != 0, "v1.0 corner block is qualified");
static_assert(mag_render_frontend_seams_v1.engine_toc != mag_render_frontend_seams_v212.engine_toc,
              "no identity is shared between retail targets");
