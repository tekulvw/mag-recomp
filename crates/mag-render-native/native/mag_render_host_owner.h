#ifndef MAG_RENDER_HOST_OWNER_H
#define MAG_RENDER_HOST_OWNER_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
#define MAG_RENDER_HOST_OWNER_ABI 1u
enum MagRenderHostBackend { MAG_RENDER_HOST_METAL=1, MAG_RENDER_HOST_VULKAN=2, MAG_RENDER_HOST_D3D12=3 };
enum MagRenderHostStatus { MAG_RENDER_HOST_OK=0, MAG_RENDER_HOST_INVALID=-1,
    MAG_RENDER_HOST_UNSUPPORTED=-2, MAG_RENDER_HOST_STALE=-3, MAG_RENDER_HOST_BUSY=-4,
    MAG_RENDER_HOST_ALLOCATION_FAILED=-5, MAG_RENDER_HOST_DEVICE_FAILED=-6 };
typedef void (*MagRenderProc)(void);
/* Provider-neutral, borrowed owner: SDK provider now, Rust provider later.
 * Getter metadata is unretained. Callback userdata must remain process-lived;
 * retain must succeed before ANY native device/queue dereference. Generation
 * mismatch or closing returns STALE. Retain pins both provider state and native
 * owner lifetime; teardown/reinit must refuse while a consumer remains pinned.
 *
 * try_begin is nonblocking and exclusive. It rejects uncommitted original work,
 * concurrent encoding/presentation, stale lifetime and actual owner failure.
 * Success holds all queue/execution serialization through encoding and native
 * commit+signal; end releases it on the same thread. Callback lock order:
 * consumer lease -> owner gate -> existing native/legacy locks. Callbacks never
 * acquire a consumer lease or wait for GPU work. Native code must not acquire
 * those same provider queue locks again while this lease is held.
 *
 * release follows genuine drain only; errors never imply terminal access.
 * Immutable metadata; serialize calls and preserve constructor thread affinity.
 * Device ownership does not itself specify guest/UI/final-present ordering:
 * frame coordinator and target leases provide that separate explicit contract.
 */
typedef struct MagRenderHostOwner {
    uint32_t abi_version,struct_size,backend,reserved;
    uint64_t lifetime;
    void *device,*queue,*userdata;
    uint32_t queue_family,reserved1;
    void *instance,*physical_device; /* Vulkan only; otherwise NULL. */
    MagRenderProc (*get_instance_proc)(void *,const char *);
    MagRenderProc (*get_device_proc)(void *,const char *);
    int (*retain)(void *,uint64_t);
    void (*release)(void *,uint64_t);
    int (*try_begin)(void *,uint64_t);
    void (*end)(void *,uint64_t);
} MagRenderHostOwner;
/* Optional enabled-device facts are captured with the same owner generation.
 * Known physical support alone is not an enabled feature. Old ABI1 owners
 * carry no such facts and keep conservative feature admission. */
#define MAG_RENDER_HOST_FEATURE_BC UINT64_C(1)
#define MAG_RENDER_HOST_FEATURE_ANISOTROPY UINT64_C(2)
#define MAG_RENDER_HOST_FEATURE_DEPTH_BOUNDS UINT64_C(4)
/* Vulkan occlusionQueryPrecise enabled: exact occlusion sample counts. Known
 * but not enabled records that precise occlusion queries are refused. */
#define MAG_RENDER_HOST_FEATURE_OCCLUSION_PRECISE UINT64_C(8)
#define MAG_RENDER_HOST_FEATURE_ALL UINT64_C(15)
typedef struct MagRenderHostOwnerV2 {
    uint32_t abi_version,struct_size;
    MagRenderHostOwner base;
    uint64_t known_features,enabled_features;
} MagRenderHostOwnerV2;
/* Optional Vulkan reserved queue order (the SDK's rsx_native_queue_order,
 * layout-identical). reserve, under the lease at the native boundary, fixes
 * the next native submission's place: original submissions made after it
 * reach the queue only after that one. submit, once per reservation, from any
 * thread and without the lease, submits `submit_info` (a VkSubmitInfo) with
 * `fence` and then the held original work; NULL abandons the reservation with
 * the same release. Returns the native submit's VkResult, or a negative host
 * status. A host provides it through mag_render_host_vulkan_queue_order, a
 * weak symbol the Vulkan backend looks up when the device is created; without
 * it reservations are UNSUPPORTED. */
#define MAG_RENDER_HOST_QUEUE_ORDER_ABI 1u
typedef struct MagRenderVulkanQueueOrder {
    uint32_t abi_version,struct_size;
    uint64_t lifetime;
    void *userdata;
    int (*reserve)(void *userdata,uint64_t lifetime,uint64_t *token);
    int (*submit)(void *userdata,uint64_t lifetime,uint64_t token,const void *submit_info,void *fence);
} MagRenderVulkanQueueOrder;
int mag_render_host_vulkan_queue_order(MagRenderVulkanQueueOrder *out);
/* submit's status for a position that no longer has a place in the order (its
 * hold expired, or never started): the batch was NOT submitted. The SDK's
 * RSX_NATIVE_QUEUE_ORDER_EXPIRED. */
#define MAG_RENDER_HOST_QUEUE_ORDER_EXPIRED (-5)
/* Optional arrival queue order (lab, Vulkan): the same descriptor, but the
 * position starts where the producer's ring watch arrives, not at reserve.
 * reserve, under the lease, only names the position (nothing is held yet);
 * the host starts the hold at the arrival and binds it to that name; submit,
 * on the encoding thread without the lease, puts the batch at the arrival, or
 * returns MAG_RENDER_HOST_QUEUE_ORDER_EXPIRED without submitting it. A host
 * provides it through mag_render_host_vulkan_queue_order_arrival, a weak
 * symbol the Vulkan backend looks up first when a device is created; nonzero
 * means not offered, and the backend falls back to the version above. */
int mag_render_host_vulkan_queue_order_arrival(MagRenderVulkanQueueOrder *out);
/* The SDK's version-2 queue order (rsx_native_queue_order_v2, layout-
 * identical), which an arrival provider adapts. */
#define MAG_RENDER_HOST_QUEUE_ORDER_V2_ABI 2u
typedef struct MagRenderVulkanQueueOrderV2 {
    uint32_t abi_version,struct_size;
    MagRenderVulkanQueueOrder base;
    uint32_t hold_timeout_ms,reserved;
    int (*arm_arrival)(void *userdata,uint64_t lifetime,uint64_t watch_cookie);
    int (*take_arrival)(void *userdata,uint64_t lifetime,uint64_t watch_cookie,uint64_t *token);
    int (*stats)(void *userdata,uint64_t lifetime,void *out);
} MagRenderVulkanQueueOrderV2;

#ifdef __cplusplus
}
#endif
#endif
