#include "mag_render_host_bridge.h"
// Host renderer behind the bridge: Metal on macOS; on Windows the D3D12
// live-draw owner unless the runtime was built with its opt-in Vulkan backend
// (PS3RECOMP_RSX_VULKAN), which then serves the same Vulkan seam as Linux.
#if defined(__APPLE__)
#define MAG_HOST_METAL 1
#elif defined(_WIN32) && !defined(PS3RECOMP_RSX_VULKAN)
#define MAG_HOST_D3D12 1
#else
#define MAG_HOST_VULKAN 1
#endif
#include <cstddef>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#if defined(__APPLE__)
#include "rsx_metal_backend.h"
#elif defined(MAG_HOST_D3D12)
#include "rsx_live_draw_owner.h"
#else
#include "rsx_vulkan_backend.h"
#endif
#if defined(MAG_HOST_VULKAN) && defined(RSX_NATIVE_VULKAN_IMAGE_ABI)
#include "mag_render_vulkan_image.h"
static_assert(MAG_RENDER_VULKAN_IMAGE_ABI == RSX_NATIVE_VULKAN_IMAGE_ABI);
static_assert(sizeof(MagRenderHostImage) == sizeof(rsx_native_image));
static_assert(alignof(MagRenderHostImage) == alignof(rsx_native_image));
static_assert(offsetof(MagRenderHostImage, resource_generation) == offsetof(rsx_native_image, resource_generation));
static_assert(offsetof(MagRenderHostImage, image) == offsetof(rsx_native_image, image));
static_assert(offsetof(MagRenderHostImage, retain) == offsetof(rsx_native_image, retain));
static_assert(offsetof(MagRenderHostImage, validate) == offsetof(rsx_native_image, validate));
static_assert(sizeof(MagRenderVulkanImage) == sizeof(rsx_native_vulkan_image));
static_assert(alignof(MagRenderVulkanImage) == alignof(rsx_native_vulkan_image));
#define VULKAN_IMAGE_FIELD(field) static_assert(offsetof(MagRenderVulkanImage, field) == offsetof(rsx_native_vulkan_image, field))
VULKAN_IMAGE_FIELD(abi_version);VULKAN_IMAGE_FIELD(struct_size);VULKAN_IMAGE_FIELD(image_bits);
VULKAN_IMAGE_FIELD(format);VULKAN_IMAGE_FIELD(usage);VULKAN_IMAGE_FIELD(aspect);
VULKAN_IMAGE_FIELD(mip_count);VULKAN_IMAGE_FIELD(layers);VULKAN_IMAGE_FIELD(samples);
VULKAN_IMAGE_FIELD(queue_family);VULKAN_IMAGE_FIELD(layout);
#undef VULKAN_IMAGE_FIELD
#endif
#if defined(MAG_HOST_D3D12) && defined(RSX_NATIVE_D3D12_IMAGE_ABI)
#include "mag_render_d3d12_image.h"
static_assert(MAG_RENDER_D3D12_IMAGE_ABI==RSX_NATIVE_D3D12_IMAGE_ABI);
static_assert(sizeof(MagRenderD3D12Image)==sizeof(rsx_native_d3d12_image));
static_assert(alignof(MagRenderD3D12Image)==alignof(rsx_native_d3d12_image));
static_assert(sizeof(MagRenderHostImage)==sizeof(rsx_native_image));
#define D3D_IMAGE_FIELD(field) static_assert(offsetof(MagRenderD3D12Image,field)==offsetof(rsx_native_d3d12_image,field))
D3D_IMAGE_FIELD(abi_version);D3D_IMAGE_FIELD(struct_size);D3D_IMAGE_FIELD(resource);D3D_IMAGE_FIELD(acquire_state);D3D_IMAGE_FIELD(handback_state);
#undef D3D_IMAGE_FIELD
static_assert(offsetof(MagRenderHostImage,image)==offsetof(rsx_native_image,image));
static_assert(offsetof(MagRenderHostImage,retain)==offsetof(rsx_native_image,retain));
static_assert(offsetof(MagRenderHostImage,validate)==offsetof(rsx_native_image,validate));
#endif
#if !defined(MAG_HOST_D3D12)
static_assert(sizeof(MagRenderHostOwner) == sizeof(rsx_native_owner));
static_assert(alignof(MagRenderHostOwner) == alignof(rsx_native_owner));
static_assert(offsetof(MagRenderHostOwner, lifetime) == offsetof(rsx_native_owner, lifetime));
static_assert(offsetof(MagRenderHostOwner, retain) == offsetof(rsx_native_owner, retain));
static_assert(offsetof(MagRenderHostOwner, try_begin) == offsetof(rsx_native_owner, try_begin));
#endif
#if defined(__APPLE__)
static_assert(sizeof(MagRenderHostImage) == sizeof(rsx_native_image));
static_assert(alignof(MagRenderHostImage) == alignof(rsx_native_image));
static_assert(offsetof(MagRenderHostImage, resource_generation) ==
              offsetof(rsx_native_image, resource_generation));
static_assert(offsetof(MagRenderHostImage, image) == offsetof(rsx_native_image, image));
static_assert(offsetof(MagRenderHostImage, retain) == offsetof(rsx_native_image, retain));
static_assert(offsetof(MagRenderHostImage, validate) == offsetof(rsx_native_image, validate));
static_assert(sizeof(MagRenderFrameSource) == sizeof(rsx_native_frame_source));
static_assert(sizeof(MagRenderHostFrame) == sizeof(rsx_native_frame));
static_assert(alignof(MagRenderHostFrame) == alignof(rsx_native_frame));
static_assert(offsetof(MagRenderHostFrame, preflight) == offsetof(rsx_native_frame, preflight));
static_assert(offsetof(MagRenderHostFrame, committed) == offsetof(rsx_native_frame, committed));
static_assert(sizeof(MagRenderFrameEvent) == sizeof(rsx_native_frame_event));
static_assert(offsetof(MagRenderFrameEvent, source) == offsetof(rsx_native_frame_event, source));
static_assert(offsetof(MagRenderFrameEvent, target_generation) ==
              offsetof(rsx_native_frame_event, target_generation));
static_assert(offsetof(MagRenderFrameEvent, presented_time) ==
              offsetof(rsx_native_frame_event, presented_time));
#endif
extern "C" int mag_render_frontend_borrow_owner(MagRenderHostOwner *out) {
    if (!out || out->abi_version != MAG_RENDER_HOST_OWNER_ABI || out->struct_size != sizeof(*out))
        return -1;
    if (mag_render_native_abi_version() != 1)
        return -2;
#if !defined(MAG_HOST_D3D12)
    rsx_native_owner owner = {};
    owner.abi_version = 1;
    owner.struct_size = sizeof(owner);
#if defined(__APPLE__)
    int status = rsx_metal_backend_borrow_owner(&owner);
#else
    int status = rsx_vulkan_backend_borrow_owner(&owner);
#endif
    if (!status)
        std::memcpy(out, &owner, sizeof(owner));
    return status;
#else
    rsx_live_draw_owner owner = {};
    owner.abi_version = RSX_LIVE_DRAW_OWNER_ABI;
    owner.struct_size = sizeof(owner);
    const int status = rsx_live_draw_borrow_owner(&owner);
    if (!status) {
        // The Windows provider has its own ABI and field order. Copy named
        // metadata only; retention still precedes every native dereference.
        MagRenderHostOwner result = {};
        result.abi_version = MAG_RENDER_HOST_OWNER_ABI;
        result.struct_size = sizeof(result);
        result.backend = MAG_RENDER_HOST_D3D12;
        result.lifetime = owner.lifetime;
        result.device = owner.device;
        result.queue = owner.queue;
        result.userdata = owner.userdata;
        result.retain = owner.retain;
        result.release = owner.release;
        result.try_begin = owner.try_begin;
        result.end = owner.end;
        *out = result;
    }
    return status;
#endif
}
extern "C" int mag_render_frontend_borrow_owner_v2(MagRenderHostOwnerV2 *out) {
    if(!out || out->abi_version!=2 || out->struct_size!=sizeof(*out))return -1;
#if defined(MAG_HOST_VULKAN) && defined(RSX_NATIVE_OWNER_FEATURE_BC)
    static_assert(sizeof(MagRenderHostOwnerV2)==sizeof(rsx_native_owner_v2));
    static_assert(offsetof(MagRenderHostOwnerV2,base)==offsetof(rsx_native_owner_v2,base));
    static_assert(offsetof(MagRenderHostOwnerV2,known_features)==offsetof(rsx_native_owner_v2,known_features));
    static_assert(offsetof(MagRenderHostOwnerV2,enabled_features)==offsetof(rsx_native_owner_v2,enabled_features));
    rsx_native_owner_v2 owner={};owner.abi_version=2;owner.struct_size=sizeof(owner);
    int status=rsx_vulkan_backend_borrow_owner_v2(&owner);
    if(!status)std::memcpy(out,&owner,sizeof(owner));
    return status;
#else
    MagRenderHostOwner owner={};owner.abi_version=1;owner.struct_size=sizeof(owner);
    int status=mag_render_frontend_borrow_owner(&owner);
    if(!status){out->base=owner;out->known_features=out->enabled_features=0;}
    return status;
#endif
}
/* The SDK's reserved queue order for the Vulkan native backend, which looks
 * this up (weakly) when a device is created. Hosts without it report
 * UNSUPPORTED and the native backend keeps synchronous commits. */
extern "C" int mag_render_host_vulkan_queue_order(MagRenderVulkanQueueOrder *out) {
    if (!out || out->abi_version != MAG_RENDER_HOST_QUEUE_ORDER_ABI || out->struct_size != sizeof(*out))
        return -1;
#if defined(MAG_HOST_VULKAN) && defined(RSX_NATIVE_QUEUE_ORDER_ABI)
    static_assert(sizeof(MagRenderVulkanQueueOrder) == sizeof(rsx_native_queue_order));
    static_assert(offsetof(MagRenderVulkanQueueOrder, lifetime) == offsetof(rsx_native_queue_order, lifetime));
    static_assert(offsetof(MagRenderVulkanQueueOrder, userdata) == offsetof(rsx_native_queue_order, userdata));
    static_assert(offsetof(MagRenderVulkanQueueOrder, reserve) == offsetof(rsx_native_queue_order, reserve));
    static_assert(offsetof(MagRenderVulkanQueueOrder, submit) == offsetof(rsx_native_queue_order, submit));
    rsx_native_queue_order order = {};
    order.abi_version = RSX_NATIVE_QUEUE_ORDER_ABI;
    order.struct_size = sizeof(order);
    const int status = rsx_vulkan_backend_queue_order(&order);
    if (!status)
        std::memcpy(out, &order, sizeof(order));
    return status;
#else
    return -2;
#endif
}
#if defined(MAG_HOST_VULKAN) && defined(RSX_NATIVE_QUEUE_ORDER_V2_ABI)
/* The arrival order (see the header). The native backend holds one reservation at a time, so
 * there is one named position: reserve names it (no hold), the ARRIVED report binds the hold token
 * the runtime started there, and submit hands the batch to the runtime with that token, or
 * abandons it. A position with no bound token was never placed: its batch is refused as expired. */
namespace {
constexpr uint32_t kArrivalHoldMs = 250;
struct Arrival {
    std::mutex mutex;
    MagRenderVulkanQueueOrderV2 order{};
    bool on{}, position{};
    uint64_t name{}, next_name{}, token{};
    MagRenderArrivalStats stats{};
};
Arrival& arrival() {
    static Arrival state;
    return state;
}
void arrival_count(uint64_t& value) {
    if (value != UINT64_MAX) ++value;
}
/* A bounded log: the first eight of each event, then powers of two. */
void arrival_report(const char* what, uint64_t count, int status) {
    if (count <= 8 || !(count & (count - 1)))
        std::fprintf(stderr, "[mag-render-arrival] %s: count=%llu status=%d\n", what, (unsigned long long)count,
                     status);
}
int arrival_reserve(void* user, uint64_t life, uint64_t* name) {
    if (!user || !name) return -1;
    *name = 0;
    Arrival& a = *static_cast<Arrival*>(user);
    std::lock_guard lock(a.mutex);
    if (!a.on || life != a.order.base.lifetime) return -3;
    if (a.position) return -4;
    a.position = true;
    a.token = 0;
    if (!++a.next_name) ++a.next_name;
    a.name = a.next_name;
    *name = a.name;
    arrival_count(a.stats.reservations);
    return 0;
}
int arrival_submit(void* user, uint64_t life, uint64_t name, const void* info, void* fence) {
    if (!user) return -1;
    Arrival& a = *static_cast<Arrival*>(user);
    MagRenderVulkanQueueOrder base{};
    uint64_t token = 0;
    {
        std::lock_guard lock(a.mutex);
        if (!a.on || life != a.order.base.lifetime || !a.position || !name || name != a.name) return -3;
        a.position = false;
        token = a.token;
        a.token = 0;
        base = a.order.base;
        if (!token) {
            // Never placed: an abandon releases nothing; a batch has no place in the order.
            if (!info) {
                arrival_count(a.stats.abandoned);
                return 0;
            }
            arrival_count(a.stats.unbound);
            a.stats.last_status = MAG_RENDER_HOST_QUEUE_ORDER_EXPIRED;
            arrival_report("batch without an arrival, not submitted", a.stats.unbound, -5);
            return MAG_RENDER_HOST_QUEUE_ORDER_EXPIRED;
        }
    }
    // Outside the lock: the runtime's submit takes its queue lock and never waits for the host.
    const int status = base.submit(base.userdata, base.lifetime, token, info, fence);
    std::lock_guard lock(a.mutex);
    a.stats.last_status = status;
    if (!info)
        arrival_count(a.stats.abandoned);
    else if (status == MAG_RENDER_HOST_QUEUE_ORDER_EXPIRED) {
        arrival_count(a.stats.expired);
        arrival_report("hold expired, batch not submitted", a.stats.expired, status);
    } else if (!status)
        arrival_count(a.stats.submitted);
    return status;
}
/* Adopts the runtime's version-2 order and fills the native backend's descriptor. */
int arrival_adopt(const MagRenderVulkanQueueOrderV2& order, MagRenderVulkanQueueOrder* out) {
    if (!order.base.lifetime || !order.base.submit || !order.arm_arrival || !order.take_arrival) return -1;
    Arrival& a = arrival();
    std::lock_guard lock(a.mutex);
    // A position of an earlier owner lifetime died with it (its token too).
    if (a.on && a.order.base.lifetime != order.base.lifetime) {
        a.position = false;
        a.token = 0;
    }
    a.order = order;
    a.on = true;
    a.stats.active = 1;
    a.stats.hold_timeout_ms = order.hold_timeout_ms;
    arrival_count(a.stats.adopted);
    *out = MagRenderVulkanQueueOrder{};
    out->abi_version = MAG_RENDER_HOST_QUEUE_ORDER_ABI;
    out->struct_size = sizeof(*out);
    out->lifetime = order.base.lifetime;
    out->userdata = &a;
    out->reserve = arrival_reserve;
    out->submit = arrival_submit;
    return 0;
}
bool arrival_order(MagRenderVulkanQueueOrderV2* out) {
    Arrival& a = arrival();
    std::lock_guard lock(a.mutex);
    if (!a.on) return false;
    *out = a.order;
    return true;
}
}  // namespace

extern "C" int mag_render_host_vulkan_queue_order_arrival(MagRenderVulkanQueueOrder *out) {
    if (!out || out->abi_version != MAG_RENDER_HOST_QUEUE_ORDER_ABI || out->struct_size != sizeof(*out))
        return -1;
    const char* requested = std::getenv("MAG_RENDER_MAIN_ARRIVAL_COMMIT");
    if (!requested || std::strcmp(requested, "1") != 0) return -2;
    static_assert(MAG_RENDER_HOST_QUEUE_ORDER_V2_ABI == RSX_NATIVE_QUEUE_ORDER_V2_ABI);
    static_assert(MAG_RENDER_HOST_QUEUE_ORDER_EXPIRED == RSX_NATIVE_QUEUE_ORDER_EXPIRED);
    static_assert(sizeof(MagRenderVulkanQueueOrderV2) == sizeof(rsx_native_queue_order_v2));
    static_assert(offsetof(MagRenderVulkanQueueOrderV2, base) == offsetof(rsx_native_queue_order_v2, base));
    static_assert(offsetof(MagRenderVulkanQueueOrderV2, hold_timeout_ms) ==
                  offsetof(rsx_native_queue_order_v2, hold_timeout_ms));
    static_assert(offsetof(MagRenderVulkanQueueOrderV2, arm_arrival) == offsetof(rsx_native_queue_order_v2, arm_arrival));
    static_assert(offsetof(MagRenderVulkanQueueOrderV2, take_arrival) ==
                  offsetof(rsx_native_queue_order_v2, take_arrival));
    static_assert(offsetof(MagRenderVulkanQueueOrderV2, stats) == offsetof(rsx_native_queue_order_v2, stats));
    rsx_native_queue_order_v2 order = {};
    order.abi_version = RSX_NATIVE_QUEUE_ORDER_V2_ABI;
    order.struct_size = sizeof(order);
    order.hold_timeout_ms = kArrivalHoldMs;
    const int status = rsx_vulkan_backend_queue_order_v2(&order);
    if (status) {
        std::fprintf(stderr, "[mag-render-arrival] the runtime refused its version-2 queue order: status=%d\n", status);
        return status;
    }
    MagRenderVulkanQueueOrderV2 adopted;
    std::memcpy(&adopted, &order, sizeof(adopted));
    return arrival_adopt(adopted, out);
}
extern "C" int mag_render_frontend_arrival_active(void) {
    MagRenderVulkanQueueOrderV2 order;
    return arrival_order(&order) ? 1 : 0;
}
extern "C" int mag_render_frontend_arrival_arm(uint64_t cookie) {
    MagRenderVulkanQueueOrderV2 order;
    if (!arrival_order(&order)) return -2;
    const int status = order.arm_arrival(order.base.userdata, order.base.lifetime, cookie);
    Arrival& a = arrival();
    std::lock_guard lock(a.mutex);
    if (status) {
        arrival_count(a.stats.arm_refused);
        a.stats.last_status = status;
        arrival_report("arm refused", a.stats.arm_refused, status);
    } else
        arrival_count(a.stats.arms);
    return status;
}
extern "C" int mag_render_frontend_arrival_take(uint64_t cookie) {
    MagRenderVulkanQueueOrderV2 order;
    if (!arrival_order(&order)) return -2;
    Arrival& a = arrival();
    {
        // No position waiting: leave the hold untaken (the runtime abandons it).
        std::lock_guard lock(a.mutex);
        if (!a.position || a.token) {
            arrival_count(a.stats.take_refused);
            a.stats.last_status = -3;
            return -3;
        }
    }
    uint64_t token = 0;
    int status = order.take_arrival(order.base.userdata, order.base.lifetime, cookie, &token);
    if (!status && !token) status = -6;
    {
        std::lock_guard lock(a.mutex);
        if (status) {
            arrival_count(a.stats.take_refused);
            a.stats.last_status = status;
            arrival_report("arrival hold refused", a.stats.take_refused, status);
            return status;
        }
        if (a.on && a.position && !a.token && a.order.base.lifetime == order.base.lifetime) {
            a.token = token;
            arrival_count(a.stats.bound);
            return 0;
        }
        arrival_count(a.stats.lost);
    }
    // The position went away meanwhile: release the hold at once.
    (void)order.base.submit(order.base.userdata, order.base.lifetime, token, nullptr, nullptr);
    return -3;
}
extern "C" int mag_render_frontend_arrival_disarm(uint64_t cookie) {
    MagRenderVulkanQueueOrderV2 order;
    if (!arrival_order(&order)) return -2;
    uint64_t token = 0;
    const int status = order.take_arrival(order.base.userdata, order.base.lifetime, cookie, &token);
    if (!status && token) (void)order.base.submit(order.base.userdata, order.base.lifetime, token, nullptr, nullptr);
    Arrival& a = arrival();
    std::lock_guard lock(a.mutex);
    arrival_count(a.stats.disarmed);
    return status;
}
extern "C" int mag_render_frontend_arrival_stats(MagRenderArrivalStats *out) {
    if (!out || out->abi_version != MAG_RENDER_ARRIVAL_STATS_ABI || out->struct_size != sizeof(*out)) return -1;
    Arrival& a = arrival();
    std::lock_guard lock(a.mutex);
    *out = a.stats;
    out->abi_version = MAG_RENDER_ARRIVAL_STATS_ABI;
    out->struct_size = sizeof(*out);
    return 0;
}
#else
/* No version-2 Vulkan queue order on this host or runtime: the arrival order is never offered. */
extern "C" int mag_render_host_vulkan_queue_order_arrival(MagRenderVulkanQueueOrder *out) {
    if (!out || out->abi_version != MAG_RENDER_HOST_QUEUE_ORDER_ABI || out->struct_size != sizeof(*out))
        return -1;
    const char* requested = std::getenv("MAG_RENDER_MAIN_ARRIVAL_COMMIT");
    static bool reported = false;
    if (requested && std::strcmp(requested, "1") == 0 && !reported) {
        reported = true;
        std::fprintf(stderr, "[mag-render-arrival] MAG_RENDER_MAIN_ARRIVAL_COMMIT=1 has no effect: this host or "
                             "runtime has no version-2 Vulkan queue order\n");
    }
    return -2;
}
extern "C" int mag_render_frontend_arrival_active(void) { return 0; }
extern "C" int mag_render_frontend_arrival_arm(uint64_t) { return -2; }
extern "C" int mag_render_frontend_arrival_take(uint64_t) { return -2; }
extern "C" int mag_render_frontend_arrival_disarm(uint64_t) { return -2; }
extern "C" int mag_render_frontend_arrival_stats(MagRenderArrivalStats *out) {
    if (!out || out->abi_version != MAG_RENDER_ARRIVAL_STATS_ABI || out->struct_size != sizeof(*out)) return -1;
    *out = MagRenderArrivalStats{};
    out->abi_version = MAG_RENDER_ARRIVAL_STATS_ABI;
    out->struct_size = sizeof(*out);
    return 0;
}
#endif
extern "C" int mag_render_frontend_borrow_image(uint64_t life, uint32_t surface, MagRenderHostImage *out) {
    if (!out || out->abi_version != MAG_RENDER_HOST_IMAGE_ABI || out->struct_size != sizeof(*out))
        return -1;
#if defined(__APPLE__)
    rsx_native_image image = {};
    image.abi_version = 1;
    image.struct_size = sizeof(image);
    int status = rsx_metal_backend_borrow_image(life, surface, &image);
    if (!status)
        std::memcpy(out, &image, sizeof(image));
    return status;
#elif defined(MAG_HOST_D3D12) && defined(RSX_NATIVE_D3D12_IMAGE_ABI)
    rsx_native_image image={};image.abi_version=1;image.struct_size=sizeof(image);
    int status=rsx_live_draw_borrow_image(life,surface,&image);
    if(!status)std::memcpy(out,&image,sizeof(image));
    return status;
#elif !defined(MAG_HOST_D3D12) && defined(RSX_NATIVE_VULKAN_IMAGE_ABI)
    rsx_native_image image = {};
    image.abi_version = 1;
    image.struct_size = sizeof(image);
    int status = rsx_vulkan_backend_borrow_image(life, surface, &image);
    if (!status)
        std::memcpy(out, &image, sizeof(image));
    return status;
#else
    (void)life;
    (void)surface;
    return -2;
#endif
}

extern "C" int mag_render_frontend_validate_image_planes(void *user, uint64_t life,
    uint64_t resource, uint64_t generation, uint32_t required) {
#if defined(__APPLE__)
    return rsx_metal_backend_validate_image_planes(user, life, resource, generation, required);
#elif defined(MAG_HOST_D3D12) && defined(RSX_NATIVE_D3D12_IMAGE_ABI)
    return rsx_live_draw_validate_image_planes(user,life,resource,generation,required);
#elif !defined(MAG_HOST_D3D12) && defined(RSX_NATIVE_VULKAN_IMAGE_ABI)
    return rsx_vulkan_backend_validate_image_planes(user, life, resource, generation, required);
#else
    (void)user; (void)life; (void)resource; (void)generation; (void)required;
    return -2;
#endif
}

extern "C" int mag_render_frontend_reserve_frame(const MagRenderHostImage *image,
                                                 const MagRenderFrameSource *source,
                                                 MagRenderHostFrame *out) {
    if (!image || !source || !out || image->abi_version != 1 || image->struct_size != sizeof(*image) ||
        source->abi_version != 1 || source->struct_size != sizeof(*source) || out->abi_version != 1 ||
        out->struct_size != sizeof(*out))
        return -1;
#if defined(__APPLE__)
    rsx_native_image native_image;
    rsx_native_frame_source native_source;
    rsx_native_frame frame = {};
    frame.abi_version = 1;
    frame.struct_size = sizeof(frame);
    std::memcpy(&native_image, image, sizeof(native_image));
    std::memcpy(&native_source, source, sizeof(native_source));
    int status = rsx_metal_backend_reserve_frame(&native_image, &native_source, &frame);
    if (!status)
        std::memcpy(out, &frame, sizeof(frame));
    return status;
#else
    return -2;
#endif
}
extern "C" int mag_render_frontend_cancel_frame(uint64_t life, uint64_t reservation) {
#if defined(__APPLE__)
    return rsx_metal_backend_cancel_frame(life, reservation);
#else
    (void)life;
    (void)reservation;
    return -2;
#endif
}
extern "C" int mag_render_frontend_poll_frames(MagRenderFrameEvent *out, uint32_t capacity, uint32_t *count) {
    if (count)
        *count = 0;
    if (!out || !count || !capacity || capacity > 64)
        return -1;
#if defined(__APPLE__)
    rsx_native_frame_event events[64] = {};
    uint32_t native_count = 0;
    int status = rsx_metal_backend_poll_frames(events, capacity, &native_count);
    if (native_count > capacity)
        return -6;
    if (native_count)
        std::memcpy(out, events, native_count * sizeof(*out));
    *count = native_count;
    return status;
#else
    return -2;
#endif
}

extern "C" int mag_render_frontend_native_boundary(uint64_t *ticket) {
    if (!ticket) return -1;
    *ticket = 0;
#if defined(__APPLE__)
    return rsx_metal_backend_native_boundary(ticket);
#elif defined(MAG_HOST_D3D12) && defined(RSX_NATIVE_D3D12_IMAGE_ABI)
    return rsx_live_draw_native_boundary(ticket);
#elif !defined(MAG_HOST_D3D12) && defined(RSX_NATIVE_VULKAN_IMAGE_ABI)
    return rsx_vulkan_backend_native_boundary(ticket);
#else
    return -2;
#endif
}

extern "C" int mag_render_frontend_shutdown_requested(uint64_t lifetime) {
#if defined(__APPLE__)
    return rsx_metal_backend_owner_shutdown_requested(lifetime);
#elif defined(MAG_HOST_D3D12)
    return rsx_live_draw_owner_shutdown_requested(lifetime);
#else
    return rsx_vulkan_backend_owner_shutdown_requested(lifetime);
#endif
}
extern "C" int mag_render_frontend_retry_shutdown(uint64_t lifetime) {
#if defined(__APPLE__)
    return rsx_metal_backend_owner_retry_shutdown(lifetime);
#elif defined(MAG_HOST_D3D12)
    return rsx_live_draw_owner_retry_shutdown(lifetime);
#else
    return rsx_vulkan_backend_owner_retry_shutdown(lifetime);
#endif
}
