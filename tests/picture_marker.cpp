// A recording backend, built as retail v1.0 and as 2.12, both inside the render-scale adapter.
#ifdef NDEBUG
#undef NDEBUG
#endif
#include "libs/video/rsx_draw_engine.h"
#include "mag_picture_marker.h"
#include <algorithm>
#include <cassert>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <string>

static const rsx_draw_backend* engine;
extern "C" void rsx_draw_engine_set_backend(const rsx_draw_backend* b) { engine = b; }
extern "C" void fixture_register(const rsx_draw_backend*);
static u32 requested;
extern "C" int rsx_vulkan_backend_set_present_scale(u32 percent) { requested = percent; return 0; }

static void setting(const char* name, const char* value) {
#ifdef _WIN32
    _putenv_s(name, value);
#else
    setenv(name, value, 1);
#endif
}

static std::string calls;
static u32 next_id, source, target, shown, width, height, vs, ps, result;
static bool fail_pipeline, fail_target, fail_depth, visible;
static float display_aspect, vertex[16];
static u32 style = 1;
enum class ProviderFault { none, invalid, exception };
static ProviderFault provider_fault;
static int queries;
static constexpr u32 vertex_value = 42, pixel_value = 13;

static bool provide(void* user, MagPictureMarker* out) {
    assert(user == &queries);
    ++queries;
    *out = {.25f, .75f, .1f, style, {1, 1, 0, 1}, display_aspect};
    if (provider_fault == ProviderFault::exception) throw 1;
    if (provider_fault == ProviderFault::invalid) out->radius = -1;
    return visible;
}

static rsx_draw_backend recording() {
    rsx_draw_backend b{};
    b.user = &calls;
    b.color_target_create = [](void* u, rsx_be_format f, u32 w, u32 h, const void*, u32) {
        assert(u == &calls && (f == RSX_BE_FMT_R8G8B8A8 || f == RSX_BE_FMT_R16G16B16A16F));
        calls += "create ";
        width = w;
        height = h;
        return fail_target ? 0u : ++next_id;
    };
    b.color_target_release = [](void*, u32 id) { assert(id); calls += "release "; };
    b.pipeline_create = [](void*, const char* vs, const char* ps, const rsx_be_render_state* state,
                           const rsx_vertex_layout_plan* layout, u32 stride, rsx_be_format f, u32 n) {
        assert(vs && ps && state->color_mask == 0xffffffffu && f == RSX_BE_FMT_R8G8B8A8 && n == 1);
        assert(layout->mask == 15 && layout->count == 4 && layout->stride == stride && stride == 64);
        calls += "pipeline ";
        return fail_pipeline ? 0u : 77u;
    };
    b.pipeline_release = [](void*, u32 id) { assert(id == 77); calls += "free "; };
    b.bind_targets = [](void*, const u32* ids, u32 n, u32 depth) {
        assert(n == 1 && depth == 99);
        target = *ids;
        calls += "bind ";
    };
    b.bind_pipeline = [](void*, u32 id) { assert(id == 77); calls += "pipe "; };
    b.bind_textures = [](void*, const u32* ids, const rsx_be_sampler_desc*, u32 mask) {
        assert(mask == 1 && *ids == source && source != target);
        calls += "texture ";
    };
    b.bind_vertex_textures = [](void*, const u32*, const rsx_be_sampler_desc*, u32 mask) {
        assert(mask == 0);
        calls += "untextured ";
    };
    b.bind_vs_constants = [](void*, const void* v, u32 n) {
        assert((v && n == sizeof(u32)) || (!v && !n));
        vs = v ? *static_cast<const u32*>(v) : 0;
        calls += v ? "vs " : "no-vs ";
    };
    b.bind_ps_constants = [](void*, const void* v, u32 n) {
        assert((v && n == sizeof(u32)) || (!v && !n));
        ps = v ? *static_cast<const u32*>(v) : 0;
        calls += v ? "ps " : "no-ps ";
    };
    b.bind_vs_constant_rows = [](void*, const void*, u32, const u32*) { assert(false); };
    b.rebind_vs_constants = [](void*) { calls += "rebind "; return vs ? 1 : 0; };
    b.set_viewport = [](void*, float x, float y, float w, float h) {
        assert(!x && !y && w == width && h == height);
        calls += "viewport ";
    };
    b.set_scissor = [](void*, u32 x, u32 y, u32 w, u32 h) {
        assert(!x && !y && w == width && h == height);
        calls += "scissor ";
    };
    b.draw = [](void*, rsx_topology t, const void* data, u32 n, u32 stride, const u32* idx, u32 count) {
        assert(t == RSX_TOPOLOGY_TRIANGLES && n == 3 && !idx && !count);
        if (stride == sizeof(u32)) {
            result = vs + ps + *static_cast<const u32*>(data);
            return;
        }
        assert(stride == sizeof vertex && !vs && !ps);
        std::memcpy(vertex, data, sizeof vertex);
        assert(vertex[2] == .25f * width && vertex[3] == .75f * height);
        assert(vertex[4] == .1f * height && vertex[5] == style);
        calls += "draw ";
    };
    b.present = [](void* user, u32 id) { assert(user == &calls); shown = id; calls += "present "; };
    b.shutdown = [](void*) { calls += "shutdown "; };
    b.depth_target_create = [](void*, u32 w, u32 h) {
        assert(w == width && h == height);
        calls += "depth ";
        return fail_depth ? 0u : 99u;
    };
    b.clear_depth_stencil = [](void*, u32, u32, float, u8) {};
    b.depth_target_release = [](void*, u32 id) { assert(id == 99); calls += "depth-free "; };
    // Additional callbacks required by the scale adapter.
    b.texture_release = b.color_target_release;
    b.readback = [](void*, u32, u32, u32, u32, u32, void*, u32) {};
    b.depth_readback = [](void*, u32, u32, u32, u32, u32, float*, u32) { return 0; };
    return b;
}

static u32 picture(u32 w, u32 h) {
    return engine->color_target_create(engine->user, RSX_BE_FMT_R8G8B8A8, w, h, nullptr, 0);
}

static void flip(const std::string& expected) {
    calls.clear();
    engine->present(engine->user, source);
    assert(calls == expected);
}

namespace shader {
using std::abs;
using std::max;
using std::min;
struct float2 {
    float x, y;
    float2(float x, float y) : x(x), y(y) {}
};
struct float4 { float x, y, z, w; };
static float length(float2 d) { return std::sqrt(d.x * d.x + d.y * d.y); }
static float saturate(float x) { return std::clamp(x, 0.f, 1.f); }
#include "marker_coverage.h"

// The marker is symmetric about both axes. Count covered pixel centres
// in one quadrant, then measure their extents in displayed pixels.
static void check_round() {
    const float4 shape{vertex[4], vertex[5], vertex[6], vertex[7]};
    const float r = shape.x;
    int ring_x = 0, ring_y = 0, outline_x = 0, outline_y = 0;
    int dot_x = 0, dot_y = 0, gap_x = height, gap_y = height;
    for (int y = 0; y < 1.5f * r; ++y) for (int x = 0; x < 1.5f * r; ++x) {
        const auto mask = coverage({x + .5f, y + .5f}, shape, vertex[12]);
        if (mask.y >= .5f) {
            outline_x = max(outline_x, x + 1);
            outline_y = max(outline_y, y + 1);
        }
        if (mask.x < .5f) continue;
        ring_x = max(ring_x, x + 1);
        ring_y = max(ring_y, y + 1);
        gap_x = min(gap_x, x);
        gap_y = min(gap_y, y);
        if (x < .35f * r && y < .35f * r) {
            dot_x = max(dot_x, x + 1);
            dot_y = max(dot_y, y + 1);
        }
    }
    const float stretch = display_aspect * height / width;
    auto round = [&](int x, int y) {
        assert(y > 0 && abs(x * stretch / y - 1) <= 2.f / y);
    };
    round(ring_x, ring_y);
    round(outline_x, outline_y);
    if (style == 1) round(dot_x, dot_y);
    if (style == 2) round(gap_x, gap_y);
}
}

static u32 draw_using_previous_constants() {
    const u32 vertices[] = {7, 8, 9};
    // As in the engine, unchanged vertex data can still need a new upload.
    calls.clear();
    if (!engine->rebind_vs_constants(engine->user))
        engine->bind_vs_constants(engine->user, &vertex_value, sizeof vertex_value);
    engine->bind_ps_constants(engine->user, &pixel_value, sizeof pixel_value);
    result = 0;
    engine->draw(engine->user, RSX_TOPOLOGY_TRIANGLES, vertices, 3, sizeof(u32), nullptr, 0);
    return result;
}

int main() {
    const auto sdk = recording();
    setting("PS3RECOMP_RSX_NATIVE_OWNER", "0");
    setting("MAG_PLAYER_RENDER_SCALE", "100");
    for (auto value : {"0", "yes", "10"}) {
        setting("MAG_GUN_AIM_MARKER", value);
        fixture_register(&sdk);
        assert(engine == &sdk && !mag_picture_marker_available());
    }
    setting("MAG_GUN_AIM_MARKER", "");
    setting("MAG_GAME_CONTROLS", "0");
    fixture_register(&sdk);
    assert(engine == &sdk && !mag_picture_marker_available());
    setting("MAG_GAME_CONTROLS", "1");
    fixture_register(&sdk);
#ifdef MAG_RETAIL_V212
    // The target predates F10. Direct does no extra SDK work, then Marker can
    // draw on that same target without restarting or resizing the window.
    assert(!requested);  // 100%: only the marker wraps the backend
    assert(mag_picture_marker_supported() && !mag_picture_marker_available());
    source = picture(320, 180);
    flip("present ");
    assert(!queries && shown == source && !mag_picture_marker_available());
    visible = true;
    mag_picture_marker_set_provider(provide, &queries);
    flip("pipeline create depth bind pipe texture untextured viewport scissor no-vs no-ps draw present ");
    assert(queries == 1 && shown == target && shown != source && mag_picture_marker_available());
    mag_picture_marker_set_provider(nullptr, nullptr);
    flip("present ");
    assert(queries == 1 && shown == source);
    assert(mag_picture_marker_aspect() == 0);
    mag_picture_marker_set_provider(provide, &queries);
    flip("bind pipe texture untextured viewport scissor no-vs no-ps draw present ");
    assert(queries == 2 && shown == target && mag_picture_marker_aspect() > 0);
    mag_picture_marker_set_provider(nullptr, nullptr);
    engine->shutdown(engine->user);
    assert(!mag_picture_marker_supported());
    queries = 0;
    visible = false;
#else
    assert(engine == &sdk && !mag_picture_marker_available());
#endif
    setting("MAG_GUN_AIM_MARKER", "1");
    setting("PS3RECOMP_RSX_NATIVE_OWNER", "1");
    assert(!mag_picture_marker_supported());
    fixture_register(&sdk);
    assert(engine == &sdk && !mag_picture_marker_available() && !mag_picture_marker_supported());
    setting("PS3RECOMP_RSX_NATIVE_OWNER", "0");
    setting("MAG_PLAYER_RENDER_SCALE", "200");
    fixture_register(&sdk);
    assert(engine != &sdk && !mag_picture_marker_available());
    setting("MAG_GUN_AIM_MARKER", "0"); // registration sampled it once
    assert(requested == 200);
    const u32 scale = 2;
    source = picture(160, 80);
    flip("pipeline present ");
    assert(shown == source && mag_picture_marker_available());
    assert(mag_picture_marker_aspect() == 2.0);
    mag_picture_marker_set_provider(provide, &queries);
    flip("present ");
    assert(queries == 1 && shown == source);
    visible = true;
    engine->bind_vs_constants(engine->user, &vertex_value, sizeof vertex_value);
    const u32 reference = draw_using_previous_constants();
    assert(reference == 62 && calls == "rebind ps ");
    const std::string draw = "bind pipe texture untextured viewport scissor no-vs no-ps draw present ";
    flip("create depth " + draw);
    const u32 first = target;
    assert(shown == first && first != source && width == 160 * scale && height == 80 * scale);
    flip(draw);
    assert(queries == 3 && shown == first && !vs && !ps);
    assert(draw_using_previous_constants() == reference && calls == "rebind vs ps ");
    assert(draw_using_previous_constants() == reference && calls == "rebind ps ");
    engine->color_target_release(engine->user, source);
    source = picture(320, 180);
    flip("release depth-free create depth " + draw);
    assert(mag_picture_marker_aspect() == 320.0 / 180);
    assert(shown == target && target != first && width == 320 * scale && height == 180 * scale);
    assert(vertex[12] == 1.f);
    engine->color_target_release(engine->user, source);
    source = picture(1280, 720);
    flip("release depth-free create depth " + draw);
    float unstretched[16];
    std::memcpy(unstretched, vertex, sizeof vertex);
    for (float aspect : {16.f / 9, 64.f / 27, 32.f / 9}) {
        display_aspect = aspect;
        for (style = 0; style <= 2; ++style) {
            flip(draw);
            if (aspect == 16.f / 9 && style == 1)
                assert(!std::memcmp(unstretched, vertex, sizeof vertex));
            shader::check_round();
        }
    }
    style = 1;
    display_aspect = 0;
    mag_picture_marker_set_provider(nullptr, nullptr);
    flip("present ");
    assert(shown == source);
    calls.clear();
    assert(mag_picture_marker_supported());
    engine->shutdown(engine->user);
    assert(!mag_picture_marker_supported());
    assert(calls == "release depth-free free shutdown " && !mag_picture_marker_available());

    setting("MAG_GUN_AIM_MARKER", "1");
    setting("MAG_PLAYER_RENDER_SCALE", "100");
    mag_picture_marker_set_provider(provide, &queries);
    for (int fault = 0; fault < 3; ++fault) {
        fixture_register(&sdk);
        source = picture(320, 180);
        fail_pipeline = fault == 0;
        fail_target = fault == 1;
        fail_depth = fault == 2;
        flip(fail_depth ? "pipeline create depth release present " : fail_target ? "pipeline create present " : "pipeline present ");
        assert(shown == source && !mag_picture_marker_available());
        assert(!mag_picture_marker_supported());
        fail_pipeline = fail_target = fail_depth = false;
        flip("present ");
        assert(shown == source && !mag_picture_marker_available());
        engine->shutdown(engine->user);
    }
    // One bad flip must not poison the registration or discard a good target.
    fixture_register(&sdk);
    source = picture(320, 180);
    const u32 good = source;
    flip("pipeline create depth " + draw);
    const u32 saved_target = target;
    const auto recover = [&] {
        flip("present ");
        assert(shown == source && mag_picture_marker_available());
        source = good;
        provider_fault = ProviderFault::none;
        flip(draw);
        assert(shown == saved_target && mag_picture_marker_available());
    };
    source = picture(320, 180);
    engine->color_target_release(engine->user, source);
    recover();
    source = engine->color_target_create(engine->user, RSX_BE_FMT_R16G16B16A16F, 320, 180, nullptr, 0);
    recover();
    provider_fault = ProviderFault::invalid;
    recover();
    provider_fault = ProviderFault::exception;
    recover();
    display_aspect = -1;
    flip("present ");
    assert(shown == source);
    display_aspect = 0;
    flip(draw);
    mag_picture_marker_set_provider(nullptr, nullptr);
    engine->shutdown(engine->user);
    for (int fault = 0; fault < 3; ++fault) {
        auto incomplete = sdk;
        if (fault == 0) incomplete.draw = nullptr;
        if (fault == 1) incomplete.bind_vs_constants = nullptr;
        if (fault == 2) incomplete.bind_ps_constants = nullptr;
        fixture_register(&incomplete);
        assert(engine == &incomplete && !mag_picture_marker_available() && !mag_picture_marker_supported());
    }
    fixture_register(nullptr);
    assert(!engine && !mag_picture_marker_available());
}
