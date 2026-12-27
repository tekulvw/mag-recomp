#include "mag_picture_marker.h"
#include "libs/video/rsx_draw_engine.h"
#ifdef MAG_PICTURE_MARKER_SCALE
#include "player_render_scale.h"
#endif

#include <atomic>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <unordered_map>

namespace {
// The engine serializes backend calls. Only provider registration and the
// availability query can race with the presenting thread.
std::mutex provider_mutex;
MagPictureMarkerProvider provider;
void* provider_user;
std::atomic<bool> has_provider, available, declined;
std::atomic<double> aspect;

struct Surface {
    rsx_be_format format;
    u32 width, height;
};
struct MarkerBackend {
    rsx_draw_backend sdk, wrapped;
    std::unordered_map<u32, Surface> surfaces;
    u32 pipeline, target, depth, width, height;
    bool warned_skip, wait_for_provider;
};
MarkerBackend marker{};

void decline(const char* reason) {
    available = false;
    aspect = 0;
    if (!declined.exchange(true))
        std::fprintf(stderr, "[MAG picture marker] not available: %s\n", reason);
}

u32 skip(u32 surface, const char* reason) {
    if (!marker.warned_skip)
        std::fprintf(stderr, "[MAG picture marker] skipping picture: %s\n", reason);
    marker.warned_skip = true;
    return surface;
}

u32 create(void* user, rsx_be_format format, u32 w, u32 h, const void* seed, u32 pitch) {
    const u32 handle = marker.sdk.color_target_create(user, format, w, h, seed, pitch);
    if (handle && !declined) {
        try {
            marker.surfaces[handle] = {format, w, h};
        } catch (...) {
            decline("cannot track surfaces");
        }
    }
    return handle;
}

void release(void* user, u32 handle) {
    marker.surfaces.erase(handle);
    marker.sdk.color_target_release(user, handle);
}

// All marker data, including physical pixel coordinates, travels in the triangle.
struct Vertex {
    float x, y, cx, cy;
    float radius, style, width, outline;
    float rgba[4];
    float stretch[4];
};

constexpr char vertex_shader[] = R"(
struct Input {
    float4 pointAndCentre : ATTR0;
    float4 shape : ATTR1;
    float4 colour : ATTR2;
    float4 stretch : ATTR3;
};
struct Output {
    float4 position : SV_Position;
    float2 centre : TEXCOORD0;
    float4 shape : TEXCOORD1;
    float4 colour : TEXCOORD2;
    float xScale : TEXCOORD3;
};
Output main(Input v) {
    Output o;
    o.position = float4(v.pointAndCentre.xy, 0, 1);
    o.centre = v.pointAndCentre.zw;
    o.shape = v.shape;
    o.colour = v.colour;
    o.xScale = v.stretch.x;
    return o;
})";

constexpr char fragment_shader[] = R"(
Texture2D picture : register(t0);
struct Input {
    float4 position : SV_Position;
    float2 centre : TEXCOORD0;
    float4 shape : TEXCOORD1;
    float4 colour : TEXCOORD2;
    float xScale : TEXCOORD3;
};
// Measure all features in displayed pixels, including the gaps and centre dot.
float2 coverage(float2 delta, float4 shape, float xScale) {
    delta.x *= xScale;
    float r = shape.x, style = shape.y;
    float distanceToCentre = length(delta);
    float edge = abs(distanceToCentre - r) - shape.z;
    if (style > 1.5)
        edge = max(edge, 0.32f * r - min(delta.x, delta.y));
    else if (style > 0.5)
        edge = min(edge, distanceToCentre - 0.25f * r);
    float ink = saturate(0.5f - edge);
    float cover = saturate(0.5f + shape.w - edge);
    return float2(ink, cover);
}
float4 main(Input v) : SV_Target0 {
    float4 pixel = picture.Load(int3(v.position.xy, 0));
    float2 mask = coverage(abs(v.position.xy - v.centre), v.shape, v.xScale);
    float ink = mask.x, cover = mask.y;
    float3 overlay = ink * v.colour.rgb + (cover - ink) * 0.025;
    return float4(pixel.rgb * (1 - cover * v.colour.a) + overlay * v.colour.a, pixel.a);
})";

u32 make_pipeline(void* user) {
    rsx_vertex_layout_plan layout{};
    layout.mask = 15;
    layout.count = 4;
    layout.stride = sizeof(Vertex);
    rsx_be_render_state state{};
    state.color_mask = 0xffffffffu;
    return marker.sdk.pipeline_create(user, vertex_shader, fragment_shader, &state,
                                      &layout, sizeof(Vertex), RSX_BE_FMT_R8G8B8A8, 1);
}

bool valid(const MagPictureMarker& m) {
    for (float c : m.rgba)
        if (!(c >= 0 && c <= 1)) return false;
    return m.x >= 0 && m.x <= 1 && m.y >= 0 && m.y <= 1 &&
           m.radius > 0 && m.radius <= 1 && m.style <= 2;
}

void release_targets(void* user) {
    if (marker.target) marker.sdk.color_target_release(user, marker.target);
    if (marker.depth) marker.sdk.depth_target_release(user, marker.depth);
    marker.target = marker.depth = 0;
}

u32 composite(void* user, u32 surface) {
    // Request the SDK handle on the first flip. Vulkan translates shaders
    // here but creates the driver pipeline on the first visible draw.
    if (!marker.pipeline) {
        marker.pipeline = make_pipeline(user);
        if (!marker.pipeline) {
            decline("pipeline creation failed");
            return surface;
        }
        available = true;
    }

    const auto it = marker.surfaces.find(surface);
    const bool usable = it != marker.surfaces.end() && it->second.format == RSX_BE_FMT_R8G8B8A8 &&
                        it->second.width && it->second.height;
    aspect = usable ? double(it->second.width) / it->second.height : 0;
    MagPictureMarker m{};
    try {
        std::unique_lock lock(provider_mutex, std::try_to_lock);
        if (!lock || !provider || !provider(provider_user, &m)) return surface;
    } catch (...) {
        // Do not unwind through the SDK's C callback on a bad provider.
        return skip(surface, "provider failed");
    }
    if (!valid(m)) return skip(surface, "invalid marker");
    if (!usable) {
        return skip(surface, "unknown or unsupported picture");
    }
    const auto [format, w, h] = it->second;
    const float x_scale = m.aspect == 0 ? 1.f : m.aspect / (float(w) / h);
    if (!(x_scale > 0 && std::isfinite(x_scale))) return skip(surface, "invalid marker aspect");
    const auto& sdk = marker.sdk;
    if (!marker.target || w != marker.width || h != marker.height) {
        release_targets(user);
        marker.target = sdk.color_target_create(user, format, w, h, nullptr, 0);
        // Metal declares depth even with testing disabled. Its fallback is
        // display-sized, which can clip a larger render-scale target.
        if (marker.target) marker.depth = sdk.depth_target_create(user, w, h);
        if (!marker.depth) {
            release_targets(user);
            decline("private target creation failed");
            return surface;
        }
        marker.width = w;
        marker.height = h;
    }

    const float r = m.radius * h;
    Vertex v{-1, -1, m.x * w, m.y * h, r, float(m.style),
             std::fmax(1.f, r * .1f), std::fmax(1.f, r * .08f), {}, {x_scale}};
    std::memcpy(v.rgba, m.rgba, sizeof v.rgba);
    Vertex triangle[] = {v, v, v};
    triangle[1].x = 3;
    triangle[2].y = 3;

    rsx_be_sampler_desc sampler{};
    sampler.wrap_s = sampler.wrap_t = sampler.wrap_r = 3; // clamp to edge
    sdk.bind_targets(user, &marker.target, 1, marker.depth);
    sdk.bind_pipeline(user, marker.pipeline);
    sdk.bind_textures(user, &surface, &sampler, 1);
    sdk.bind_vertex_textures(user, nullptr, nullptr, 0);
    sdk.set_viewport(user, 0, 0, float(w), float(h));
    sdk.set_scissor(user, 0, 0, w, h);
    // A flush can leave offsets into the previous Metal staging buffer.
    // Empty binds also make rebind_vs_constants return false on both SDKs,
    // so the next engine draw uploads its own constants again.
    sdk.bind_vs_constants(user, nullptr, 0);
    sdk.bind_ps_constants(user, nullptr, 0);
    sdk.draw(user, RSX_TOPOLOGY_TRIANGLES, triangle, 3, sizeof(Vertex), nullptr, 0);
    return marker.target;
}

void present(void* user, u32 surface) {
    // Direct forwards the original surface and never asks the SDK for a pipeline.
    const bool active = !declined && (!marker.wait_for_provider || has_provider.load());
    // After a switch back to Direct the old flip must not authorize a new turn.
    if (!active && marker.pipeline) aspect = 0;
    marker.sdk.present(user, active ? composite(user, surface) : surface);
}

void shutdown(void* user) {
    declined = true;
    available = false;
    aspect = 0;
    release_targets(user);
    if (marker.pipeline) marker.sdk.pipeline_release(user, marker.pipeline);
    marker.pipeline = 0;
    marker.surfaces.clear();
    if (marker.sdk.shutdown) marker.sdk.shutdown(user);
}

bool enabled(const char* name) {
    const char* value = std::getenv(name);
    return value && !std::strcmp(value, "1");
}
} // namespace

void mag_picture_marker_set_provider(MagPictureMarkerProvider fn, void* user) {
    std::lock_guard lock(provider_mutex);
    provider = fn;
    provider_user = user;
    has_provider = fn != nullptr;
}

double mag_picture_marker_aspect() {
    return aspect.load();
}

bool mag_picture_marker_supported() {
    return !declined && !enabled("PS3RECOMP_RSX_NATIVE_OWNER");
}

bool mag_picture_marker_available() {
    return available.load();
}

const rsx_draw_backend* mag_picture_marker_backend(const rsx_draw_backend* backend) {
    available = false;
    aspect = 0;
    marker = {};
    declined = !backend;
    if (!backend) return backend;
    const auto forced = mag_gun_marker_override();
#ifdef MAG_PICTURE_MARKER_LIVE
    // F10 can request the marker long after colour targets were allocated.
    // Track their dimensions from registration, even when starting in Direct.
    marker.wait_for_provider = !forced.has_value();
    const char* controls = std::getenv("MAG_GAME_CONTROLS");
    if (forced == false || (!forced && controls && !std::strcmp(controls, "0"))) return backend;
#else
    if (!forced.value_or(false)) return backend;
#endif
    if (enabled("PS3RECOMP_RSX_NATIVE_OWNER")) {
        decline("native owner enabled");
        return backend;
    }
    if (!backend->present || !backend->color_target_create || !backend->color_target_release ||
        !backend->depth_target_create || !backend->depth_target_release ||
        !backend->pipeline_create || !backend->pipeline_release || !backend->bind_targets ||
        !backend->bind_pipeline || !backend->bind_textures || !backend->bind_vertex_textures ||
        !backend->bind_vs_constants || !backend->bind_ps_constants ||
        !backend->set_viewport || !backend->set_scissor || !backend->draw) {
        decline("incomplete backend");
        return backend;
    }
    marker.sdk = marker.wrapped = *backend;
    marker.wrapped.color_target_create = create;
    marker.wrapped.color_target_release = release;
    marker.wrapped.present = present;
    marker.wrapped.shutdown = shutdown;
    return &marker.wrapped;
}

extern "C" void mag_picture_marker_set_backend(const rsx_draw_backend* backend) {
    // Scale wraps the marker so the marker sees physical sizes and its own
    // shader and private target never go through the scale adapter.
#ifdef MAG_PICTURE_MARKER_SCALE
    mag_player_set_render_backend(mag_picture_marker_backend(backend));
#else
    rsx_draw_engine_set_backend(mag_picture_marker_backend(backend));
#endif
}
