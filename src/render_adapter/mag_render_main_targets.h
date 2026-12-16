#pragma once
/* The host's surface resolver for the retail 2.12 Main window, lab only
 * (crates/mag-render-adapter-scene/src/v212_main_targets.rs; docs/render-frontend/retail-v2.12.md,
 * "Surface identities").
 *
 * The window binds Main's colour and depth targets, and render-target textures, by surface key:
 * one plane's RSX location, offset, pitch, guest format code, physical size and sample grid.
 * The resolver turns a key into a borrowed host image:
 *
 *   1. it looks the key up with the runtime's explicit image lookup, which matches only an
 *      existing allocation with exactly that identity, never the current target or a created
 *      one. A depth key also matches the allocation at its canvas-covering size, because the
 *      runtime sizes depth allocations to cover its canvas;
 *   2. it borrows the allocation by its backend handle, under the owner's lifetime;
 *   3. it looks the key up again, and refuses the result unless it names the same handle and
 *      the borrowed image has the allocation's size.
 *
 * All three run under the serialized consumer lease, which the runtime asks callers to hold
 * across a lookup and its borrow; the second lookup covers runtimes where the lease is a
 * no-op. The answer carries the generation the image was borrowed at: the owner's reservation
 * refuses an image borrowed again at another one, and the commit validates it again.
 *
 * Nothing here creates, copies or clears an image. */
#include "mag_render_host_bridge.h"
#include "mag_render_v212_main.h"
#include <cstdint>

/* The runtime's explicit image lookup records (libs/video/rsx_native_handoff.h). */
struct rsx_native_image_key;
struct rsx_native_image_match;

/* The runtime calls the resolver makes, replaceable for tests. lease_begin and lease_end may
 * be null (no lease). */
struct MagRenderMainSurfaceOps {
    void (*lease_begin)();
    void (*lease_end)();
    int (*lookup)(const rsx_native_image_key*, rsx_native_image_match*);
    int (*canvas)(uint32_t dimensions[2]);
    int (*borrow)(uint64_t owner_lifetime, uint32_t surface, MagRenderHostImage*);
};

/* The resolver's state: its runtime calls and the owner lifetime images are borrowed under. */
struct MagRenderMainSurfaceResolver {
    const MagRenderMainSurfaceOps* ops;
    uint64_t owner_lifetime;
};

/* The runtime's own calls. */
const MagRenderMainSurfaceOps& mag_render_main_surface_ops() noexcept;

/* A MagRenderV212SurfaceResolve over a MagRenderMainSurfaceResolver (userdata). Returns 0 with
 * out filled, or a MAG_RENDER_V212_RESOLVE_* refusal with out zeroed. */
extern "C" int32_t mag_render_main_resolve_surface(void* userdata, const MagRenderV212SurfaceKey* key,
                                                   MagRenderV212ResolvedSurface* out) noexcept;
