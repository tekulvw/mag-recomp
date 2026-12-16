/* The host's surface resolver for the retail 2.12 Main window (see the header). */
#include "mag_render_main_targets.h"
#include "libs/video/rsx_native_handoff.h"
#include <algorithm>

extern "C" {
/* The runtime's serialized FIFO consumer lease (libs/video/cellGcmSys.h); reentrant on one
 * thread, and a no-op unless the runtime's deferred reports are on. */
void cellGcm_rsx_consumer_begin(void);
void cellGcm_rsx_consumer_end(void);
}

namespace {
constexpr uint32_t kColour = RSX_NATIVE_COLOR_IMAGE;
constexpr uint32_t kDepth = RSX_NATIVE_DEPTH_IMAGE;

/* The runtime lookup's status as a resolver refusal: 1 found; 0 absent or ambiguous; -1 a key
 * it refuses; -4 busy (mid-primitive, or the owner gate refused); anything else (-3 inactive,
 * -6 failed) a failure. */
int32_t lookup_refusal(int status) noexcept {
    switch (status) {
    case 0: return MAG_RENDER_V212_RESOLVE_ABSENT;
    case -1: return MAG_RENDER_V212_RESOLVE_INVALID;
    case -4: return MAG_RENDER_V212_RESOLVE_BUSY;
    default: return MAG_RENDER_V212_RESOLVE_FAILED;
    }
}
/* A borrow's status as a refusal: -4 busy, -6 failed; any other refusal (a format or kind that
 * cannot be imported, a stale lifetime, no native owner) leaves the allocation unborrowable. */
int32_t borrow_refusal(int status) noexcept {
    switch (status) {
    case -4: return MAG_RENDER_V212_RESOLVE_BUSY;
    case -6: return MAG_RENDER_V212_RESOLVE_FAILED;
    default: return MAG_RENDER_V212_RESOLVE_UNBORROWABLE;
    }
}

rsx_native_image_match empty_match() noexcept {
    rsx_native_image_match match{};
    match.abi_version = 1;
    match.struct_size = sizeof match;
    return match;
}

struct Lease {
    const MagRenderMainSurfaceOps& ops;
    explicit Lease(const MagRenderMainSurfaceOps& o) noexcept : ops(o) {
        if (ops.lease_begin) ops.lease_begin();
    }
    ~Lease() {
        if (ops.lease_end) ops.lease_end();
    }
    Lease(const Lease&) = delete;
    Lease& operator=(const Lease&) = delete;
};

/* Finds the allocation for key. A depth key that finds none at its own size is looked up again
 * at the size the runtime gives a new depth allocation: the key's size grown to cover the
 * canvas. Returns 1 with key holding the size that matched, or the lookup's last status. */
int find(const MagRenderMainSurfaceOps& ops, rsx_native_image_key& key, rsx_native_image_match& match) noexcept {
    match = empty_match();
    int status = ops.lookup(&key, &match);
    if (status != 0 || key.kind != kDepth || !ops.canvas) return status;
    uint32_t canvas[2] = {};
    if (ops.canvas(canvas) != 0) return status;
    rsx_native_image_key covering = key;
    covering.width = std::max(key.width, canvas[0]);
    covering.height = std::max(key.height, canvas[1]);
    if (covering.width == key.width && covering.height == key.height) return status;
    match = empty_match();
    status = ops.lookup(&covering, &match);
    if (status == 1) key = covering;
    return status;
}

int32_t resolve(const MagRenderMainSurfaceResolver& resolver, const MagRenderV212SurfaceKey& in,
                MagRenderV212ResolvedSurface& out) noexcept {
    const MagRenderMainSurfaceOps* ops = resolver.ops;
    if (!ops || !ops->lookup || !ops->borrow || !resolver.owner_lifetime) return MAG_RENDER_V212_RESOLVE_FAILED;
    if ((in.kind != kColour && in.kind != kDepth) || in.location > 1 || !in.width || !in.height)
        return MAG_RENDER_V212_RESOLVE_INVALID;
    rsx_native_image_key key{};
    key.abi_version = 1;
    key.struct_size = sizeof key;
    key.kind = in.kind;
    key.location = in.location;
    key.offset = in.offset;
    key.pitch = in.pitch;
    key.format = in.format;
    key.width = in.width;
    key.height = in.height;
    key.aa_grid = in.aa_grid;

    Lease lease(*ops);
    rsx_native_image_match first{};
    int status = find(*ops, key, first);
    if (status != 1) return lookup_refusal(status);
    if (!first.native_handle || first.kind != key.kind) return MAG_RENDER_V212_RESOLVE_FAILED;
    MagRenderHostImage image{};
    image.abi_version = MAG_RENDER_HOST_IMAGE_ABI;
    image.struct_size = sizeof image;
    status = ops->borrow(resolver.owner_lifetime, first.native_handle, &image);
    if (status) return borrow_refusal(status);
    // The same allocation must still hold the key after the borrow.
    rsx_native_image_match second = empty_match();
    status = ops->lookup(&key, &second);
    if (status != 1 || second.native_handle != first.native_handle) return MAG_RENDER_V212_RESOLVE_CHANGED;
    if (image.resource_id != first.native_handle || !image.resource_generation ||
        image.owner_lifetime != resolver.owner_lifetime || image.width != second.width ||
        image.height != second.height)
        return MAG_RENDER_V212_RESOLVE_CHANGED;
    if (!image.format) return MAG_RENDER_V212_RESOLVE_UNBORROWABLE;
    out.surface = first.native_handle;
    out.format = image.format;
    out.width = image.width;
    out.height = image.height;
    out.cleared_planes = second.queued_clear_planes & 7u;
    out.reserved = 0;
    out.generation = image.resource_generation;
    return 0;
}
} // namespace

const MagRenderMainSurfaceOps& mag_render_main_surface_ops() noexcept {
    static const MagRenderMainSurfaceOps ops{cellGcm_rsx_consumer_begin, cellGcm_rsx_consumer_end,
                                             rsx_draw_engine_native_image, rsx_draw_engine_native_canvas,
                                             mag_render_frontend_borrow_image};
    return ops;
}

extern "C" int32_t mag_render_main_resolve_surface(void* userdata, const MagRenderV212SurfaceKey* key,
                                                   MagRenderV212ResolvedSurface* out) noexcept {
    if (!out) return MAG_RENDER_V212_RESOLVE_INVALID;
    *out = MagRenderV212ResolvedSurface{};
    if (!userdata || !key) return MAG_RENDER_V212_RESOLVE_INVALID;
    MagRenderV212ResolvedSurface found{};
    const int32_t status = resolve(*static_cast<const MagRenderMainSurfaceResolver*>(userdata), *key, found);
    if (!status) *out = found;
    return status;
}
