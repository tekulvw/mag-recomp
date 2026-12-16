#ifndef MAG_RENDER_HOST_BRIDGE_H
#define MAG_RENDER_HOST_BRIDGE_H
#include "mag_render_host_frame.h"
#include "mag_render_host_image.h"
#include "mag_render_host_owner.h"
#ifdef __cplusplus
extern "C" {
#endif
/* Narrow original-owner metadata only. No discovery/new device, guest packet
 * construction, or fallback. Caller must retain returned metadata before use. */
int mag_render_frontend_native_boundary(uint64_t *original_ticket);
/* Explicit host lifecycle only, outside consumer callback/owner gate. Normal
 * worker drop does not request SDK teardown; retry is qualified by owner life. */
int mag_render_frontend_shutdown_requested(uint64_t owner_lifetime);
int mag_render_frontend_retry_shutdown(uint64_t owner_lifetime);
int mag_render_frontend_borrow_owner(MagRenderHostOwner *);
int mag_render_frontend_borrow_owner_v2(MagRenderHostOwnerV2 *);
int mag_render_frontend_borrow_image(uint64_t owner_lifetime, uint32_t backend_surface, MagRenderHostImage *);
/* Plane initialization callback uses the retained image's existing identity and
 * userdata. Call under its native owner lease after the original boundary.
 * COLOR1/DEPTH2/STENCIL4 are actual full clears, not GPU completion evidence. */
int mag_render_frontend_validate_image_planes(void *, uint64_t owner_lifetime,
    uint64_t resource_id, uint64_t resource_generation, uint32_t required_planes);
int mag_render_frontend_reserve_frame(const MagRenderHostImage *, const MagRenderFrameSource *,
                                      MagRenderHostFrame *);
int mag_render_frontend_cancel_frame(uint64_t owner_lifetime, uint64_t reservation);
int mag_render_frontend_poll_frames(MagRenderFrameEvent *, uint32_t capacity, uint32_t *count);
uint32_t mag_render_native_abi_version(void);
/* Arrival commit (lab, opt-in: MAG_RENDER_MAIN_ARRIVAL_COMMIT=1 on a Vulkan host whose runtime
 * offers the version-2 queue order; docs/render-frontend/design/main-cutover.md). When the switch
 * is set, the native Vulkan backend takes its queue order from
 * mag_render_host_vulkan_queue_order_arrival (mag_render_host_owner.h), which requests the
 * runtime's version 2 with a 250 ms hold deadline. A reservation then only names the position;
 * the producer arms its ring watch's cookie (arm, any thread, before the writer can run), and the
 * watch's ARRIVED report takes the hold the runtime started there and binds it to the named
 * position (take), so the native batch goes on the queue exactly at the arrival. A watch that is
 * cancelled is disarmed (disarm). Every call returns -2 while the arrival order is not in use. */
typedef struct MagRenderArrivalStats {
    uint32_t abi_version, struct_size;
    uint64_t adopted, reservations, arms, arm_refused, bound, take_refused, lost;
    uint64_t submitted, expired, unbound, abandoned, disarmed;
    int32_t last_status;
    uint32_t active, hold_timeout_ms, reserved;
} MagRenderArrivalStats;
#define MAG_RENDER_ARRIVAL_STATS_ABI 1u
/* 1 when the native backend took the arrival order, else 0. */
int mag_render_frontend_arrival_active(void);
/* The runtime's arm_arrival for this watch cookie: 0 armed, else its refusal. */
int mag_render_frontend_arrival_arm(uint64_t watch_cookie);
/* From the watch's ARRIVED report: takes the hold the runtime started at the arrival and binds it
 * to the outstanding position, 0. Else nothing is bound: the runtime's refusal (-3 not armed or
 * stale, -4 busy, -6 failed), or -3 when no position is waiting for it (a hold taken then is
 * abandoned at once). A hold not taken is abandoned by the runtime when the report returns. */
int mag_render_frontend_arrival_take(uint64_t watch_cookie);
/* Disarms a cookie whose watch was cancelled (the runtime's take before the report). A hold
 * handed over anyway is abandoned. Returns the runtime's status (-3: disarmed). */
int mag_render_frontend_arrival_disarm(uint64_t watch_cookie);
int mag_render_frontend_arrival_stats(MagRenderArrivalStats *out);
#ifdef __cplusplus
}
#endif
#endif
