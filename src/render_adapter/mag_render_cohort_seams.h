/* Per-target guest identities of the retained cohort observers.
 *
 * Each retail target has its own table, selected by MAG_RETAIL_V212 at compile time, with no
 * fallback between images. The values are identities (return addresses of the observed calls,
 * TOC values and slots, job-type records), the stack frame and the registers that hold a value
 * at a seam, and data offsets needed to read guest memory; they never describe behaviour. A
 * zero identity or a negative register marks a fact that is not yet qualified on that target:
 * every check that needs it declines. The 2.12 values and their evidence are in
 * docs/render-frontend/retail-v2.12.md; the seams that call these observers are pinned by
 * tools/render_hooks/cohort.py (v1.0) and tools/v212_render_hooks.py (2.12). */
#pragma once
#include <cstdint>

struct MagRenderCohortSeams {
    struct Caller { uint64_t lr, toc; };
    // Return addresses of the observed phase calls, with r2 where the observer checks it.
    Caller regular[2];
    uint64_t minimap_lr[2], main_lr[2];
    uint64_t sort_lr, depth_sort_lr, root_lr, depth_root_lr, producer_lr;
    // The two joins Main waits on: return addresses, job types and their shared dependency.
    uint64_t join_lr[2];
    uint32_t join_type[2], join_dependency;
    // The list the second join passes instead when the frame-end job free names the job's own list
    // (docs/frame-end-job-free.md, retail 2.12); that hook acts before the join's scope opens. v1.0 has
    // no such hook, so its value repeats the dependency.
    uint32_t join_own_list;
    // Barriers of the Regular phase and of the minimap phase, and the identity each passes.
    uint64_t regular_barrier_lr, minimap_barrier_lr[2];
    uint32_t regular_barrier_identity, minimap_barrier_identity;
    // The sort job's four submissions. v1.0 learns the sort job type at the sort-selection
    // seam; a target without that seam lists its sort job types instead (zero: unused entry).
    // Every submission of one sort has the same type.
    uint64_t sort_submit_lr[4];
    bool sort_selected_seam;
    int64_t sort_type_slot;
    uint32_t sort_types[3];
    // The flush submission the Main and Depth captures start from, and their job types. The
    // Shadow type is recorded for the trace and the cutover; no observer acts on it yet.
    uint64_t flush_submit_lr;
    uint32_t flush_main_type, flush_depth_type, flush_shadow_type;
    // Root: the TOC slot of the cohort marker base and the root's stack frame.
    int64_t marker_slot;
    uint64_t root_frame;
    // Registers at the flush submission (camera, bucket, pass, marker) and at a sort
    // submission's entry (bucket). Negative: not qualified. On 2.12 the camera and the pass are
    // not in fixed registers at the flush submission; the submission-level design reads the run
    // from its root input instead (docs/render-frontend/design/main-cutover.md).
    int reg_camera, reg_bucket, reg_pass, reg_marker, reg_submit_bucket;
    // Producer sources read build-specific TOC displacements (mag-render-behavior producers.rs).
    bool producer_sources;
    // Data offsets: renderer bank arena, cohort marker block and its per-camera stride.
    uint32_t renderer_arena, marker_block, marker_camera_stride;
};

constexpr MagRenderCohortSeams mag_render_cohort_seams_v1{
    {{0x14200, 0x1b25b30}, {0xd11834, 0x1b94d70}},
    {0xded2c, 0}, {0xd11714, 0},
    0xd11268, 0xd0d0b8, 0xd11438, 0xd0c3a8, 0xd0d1c0,
    {0xd11358, 0xd11368},
    {0x1f6c740, 0x1f6c560}, 0x1e82ef0, 0x1e82ef0,
    0xd0d044, {0xd09a08, 0},
    0x1e0eb14, 0x1e0eb24,
    {0xcfdbb0, 0xcfdcac, 0xcfdda8, 0xcfdea4},
    true, -0x2ab4, {0, 0, 0},
    0xcff5a4,
    0x1f6b930, 0x1f6ba00, 0,
    -0x2af8, 0x4d0,
    14, 17, 19, 25, 24,
    true,
    0x31d0, 0x2bb0, 0x140,
};

// Retail 2.12: one TOC; Main and the minimap phase each have two call sites; the root's frame
// grew. The seam trace (docs/render-frontend/retail-v2.12.md) qualified the join dependency,
// the Regular barrier's identity, the sort and flush job types, the root frame and the marker
// register. The minimap barrier's identity was never observed, the registers holding camera,
// bucket and pass are not qualified, and the producer sources wait for the 2.12 TOC
// displacements, so the Main and Depth captures decline.
constexpr MagRenderCohortSeams mag_render_cohort_seams_v212{
    {{0x1956c, 0x15eca10}, {0x1b7e04, 0x15eca10}},
    {0xc2344, 0xc236c}, {0x1b7e68, 0x1b7d74},
    0x1b78a8, 0x1b3894, 0x1b7a88, 0x1b2ddc, 0x1b3998,
    {0x1b79a0, 0x1b79b0},
    // Join types; the dependency both joins pass in r4; the second job's own list.
    {0x176a610, 0x176a430}, 0x1768cf0, 0x1768c00,
    0x1b3820, {0x1b0de0, 0x1b0d7c},
    // The Regular barrier's r5; the minimap barrier's is unqualified.
    0x1768914, 0,
    {0x1abd74, 0x1abe74, 0x1abf74, 0x1ac074},
    // Sort types by family (job user block +0x14): Main 0, Depth 3, families 1 and 2.
    false, 0, {0x1769c10, 0x1769ce0, 0x1769db0},
    0x1ad8bc,
    // Main, Depth and Shadow flush types.
    0x1769730, 0x1769800, 0x17698d0,
    0x1b98, 0x7d0,
    // Only the marker (r25) is qualified; see the register comment above.
    -1, -1, -1, 25, -1,
    false,
    0x31d0, 0x2bb0, 0x140,
};

#if defined(MAG_RETAIL_V212) && MAG_RETAIL_V212
inline constexpr const MagRenderCohortSeams& mag_render_cohort_seams = mag_render_cohort_seams_v212;
#else
inline constexpr const MagRenderCohortSeams& mag_render_cohort_seams = mag_render_cohort_seams_v1;
#endif

// True when `lr` is one of a seam's nonzero return addresses.
constexpr bool mag_render_seam_lr(const uint64_t (&lrs)[2], uint64_t lr) {
    return lr && (lrs[0] == lr || lrs[1] == lr);
}

static_assert(mag_render_cohort_seams_v1.sort_selected_seam && mag_render_cohort_seams_v1.producer_sources,
              "the v1.0 observers are unchanged");
static_assert(mag_render_cohort_seams_v1.flush_submit_lr != mag_render_cohort_seams_v212.flush_submit_lr,
              "no identity is shared between retail targets");
