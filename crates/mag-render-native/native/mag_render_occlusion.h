#ifndef MAG_RENDER_OCCLUSION_H
#define MAG_RENDER_OCCLUSION_H
#include "mag_render_imported_image.h"
#ifdef __cplusplus
extern "C" {
#endif
/* Scene V6: opt-in occlusion queries over V5. Query i counts the samples that
 * pass the depth and stencil tests over draws first_draw..first_draw+
 * draw_count-1 of pass `pass` (zero draws count zero). Queries are sorted by
 * pass, then first draw, never overlap, and their slots are exactly
 * 0..query_count-1. PRECISE asks for exact counts; a backend that cannot count
 * exactly returns UNSUPPORTED before any queue effect. Without it a count is
 * only zero versus nonzero. Encoding records each query around its draws and
 * resolves every slot into host-visible memory at the end of the submission;
 * nothing waits for the GPU in the submit path. */
#define MAG_NATIVE_OCCLUSION_PRECISE 1u
#define MAG_NATIVE_MAX_OCCLUSION_QUERIES MAG_NATIVE_SCENE_MAX_DRAWS
typedef struct mag_native_occlusion_query {
    uint32_t pass, first_draw, draw_count, slot;
} mag_native_occlusion_query;
typedef struct mag_native_scene_v6 {
    uint32_t struct_size, abi_version;
    mag_native_scene_v5 base;
    const mag_native_occlusion_query *queries;
    uint32_t query_count, flags;
} mag_native_scene_v6;
/* Pure table check against the passes of `scene` (query_count >= 1). */
int mag_native_occlusion_validate(const mag_native_scene *scene, const mag_native_occlusion_query *queries,
                                  uint32_t query_count, uint32_t flags);
/* As submit_scene_v5 (target/frame, reservations and imports included), plus
 * the query set. Backends without queries return UNSUPPORTED. */
int mag_native_submit_scene_v6(mag_native_device *, const mag_native_scene_v6 *, const mag_native_image *,
                               const MagRenderHostFrame *, mag_native_ticket *);
/* The counts of a V6 submission whose terminal event poll already returned,
 * in slot order; count must equal its query_count. Each set is held from that
 * poll until it is taken here (at most MAG_NATIVE_OCCLUSION_HELD sets; the
 * oldest is dropped first). STALE: unknown, failed, dropped or already taken. */
#define MAG_NATIVE_OCCLUSION_HELD 4u
int mag_native_scene_query_results(mag_native_device *, mag_native_ticket, uint64_t *out, uint32_t count);
int mag_native_scene_v6_layout(uint32_t *, uint32_t);
#ifdef __cplusplus
}
#endif
#endif
