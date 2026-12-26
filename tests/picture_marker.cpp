// A recording backend. Build both as retail 2.12 (alone) and with render scale.
#ifdef NDEBUG
#undef NDEBUG
#endif
#include "libs/video/rsx_draw_engine.h"
#include "mag_picture_marker.h"
#include <cassert>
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
static u32 next_id, source, target, shown, width, height, constants, result;
static bool fail_pipeline, fail_target, fail_depth, visible;
static int queries;

static bool provide(void* user, MagPictureMarker* out) {
    assert(user == &queries);
    ++queries;
    *out = {.25f, .75f, .1f, 1, {1, 1, 0, 1}};
    return visible;
}

static rsx_draw_backend recording() {
    rsx_draw_backend b{};
    b.user = &calls;
    b.color_target_create = [](void* u, rsx_be_format f, u32 w, u32 h, const void*, u32) {
        assert(u == &calls && f == RSX_BE_FMT_R8G8B8A8);
        calls += "create ";
        width = w;
        height = h;
        return fail_target ? 0u : ++next_id;
    };
    b.color_target_release = [](void*, u32 id) { assert(id); calls += "release "; };
    b.pipeline_create = [](void*, const char* vs, const char* ps, const rsx_be_render_state* state,
                           const rsx_vertex_layout_plan* layout, u32 stride, rsx_be_format f, u32 n) {
        assert(vs && ps && state->color_mask == 0xffffffffu && f == RSX_BE_FMT_R8G8B8A8 && n == 1);
        assert(layout->count == 3 && layout->stride == stride && stride == 48);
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
        assert(n == sizeof(u32));
        constants = *static_cast<const u32*>(v);
        calls += "constants ";
    };
    b.bind_ps_constants = b.bind_vs_constants;
    b.bind_vs_constant_rows = [](void*, const void*, u32, const u32*) { assert(false); };
    b.rebind_vs_constants = [](void*) { calls += "rebind "; return 1; };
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
            result = constants + *static_cast<const u32*>(data);
            return;
        }
        assert(stride == 48);
        float v[12];
        std::memcpy(v, data, sizeof v);
        assert(v[2] == .25f * width && v[3] == .75f * height && v[4] == .1f * height && v[5] == 1);
        calls += "draw ";
    };
    b.present = [](void* user, u32 id) { assert(user == &calls); shown = id; calls += "present "; };
    b.shutdown = [](void*) { calls += "shutdown "; };
    b.depth_target_create = [](void*, u32 w, u32 h) {
        assert(w == width && h == height);
        calls += "depth ";
        return fail_depth ? 0u : 99u;
    };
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

static u32 draw_using_previous_constants() {
    const u32 vertices[] = {7, 8, 9};
    assert(engine->rebind_vs_constants(engine->user));
    result = 0;
    engine->draw(engine->user, RSX_TOPOLOGY_TRIANGLES, vertices, 3, sizeof(u32), nullptr, 0);
    return result;
}

int main() {
    const auto sdk = recording();
    setting("PS3RECOMP_RSX_NATIVE_OWNER", "0");
    setting("MAG_PLAYER_RENDER_SCALE", "100");
    for (auto value : {"", "0", "yes", "10"}) {
        setting("MAG_GUN_AIM_MARKER", value);
        fixture_register(&sdk);
        assert(engine == &sdk && !mag_picture_marker_available());
    }
    setting("MAG_GUN_AIM_MARKER", "1");
    setting("PS3RECOMP_RSX_NATIVE_OWNER", "1");
    fixture_register(&sdk);
    assert(engine == &sdk && !mag_picture_marker_available());
    setting("PS3RECOMP_RSX_NATIVE_OWNER", "0");
    setting("MAG_PLAYER_RENDER_SCALE", "200");
    fixture_register(&sdk);
    assert(engine != &sdk && !mag_picture_marker_available());
    setting("MAG_GUN_AIM_MARKER", "0"); // registration sampled it once
    const u32 scale = requested ? 2 : 1;
#ifdef MAG_RETAIL_V212
    assert(requested == 0);
#else
    assert(requested == 200);
#endif
    source = picture(160, 80);
    flip("pipeline present ");
    assert(shown == source && mag_picture_marker_available());
    mag_picture_marker_set_provider(provide, &queries);
    flip("present ");
    assert(queries == 1 && shown == source);
    visible = true;
    const u32 value = 42;
    engine->bind_vs_constants(engine->user, &value, sizeof value);
    const u32 reference = draw_using_previous_constants();
    assert(reference == 49);
    const std::string draw = "bind pipe texture untextured viewport scissor draw present ";
    flip("create depth " + draw);
    const u32 first = target;
    assert(shown == first && first != source && width == 160 * scale && height == 80 * scale);
    flip(draw);
    assert(queries == 3 && shown == first && constants == value);
    assert(draw_using_previous_constants() == reference);
    engine->color_target_release(engine->user, source);
    source = picture(320, 180);
    flip("release depth-free create depth " + draw);
    assert(shown == target && target != first && width == 320 * scale && height == 180 * scale);
    mag_picture_marker_set_provider(nullptr, nullptr);
    flip("present ");
    assert(shown == source);
    calls.clear();
    engine->shutdown(engine->user);
    assert(calls == "release depth-free free shutdown " && !mag_picture_marker_available());

    setting("MAG_GUN_AIM_MARKER", "1");
    setting("MAG_PLAYER_RENDER_SCALE", "100");
    mag_picture_marker_set_provider(provide, &queries);
    for (int fault = 0; fault < 4; ++fault) {
        fixture_register(&sdk);
        source = picture(320, 180);
        fail_pipeline = fault == 0;
        fail_target = fault == 1;
        fail_depth = fault == 3;
        if (fault == 2) engine->color_target_release(engine->user, source);
        flip(fail_depth ? "pipeline create depth release present " : fail_target ? "pipeline create present " : "pipeline present ");
        assert(shown == source && !mag_picture_marker_available());
        fail_pipeline = fail_target = fail_depth = false;
        flip("present ");
        assert(shown == source && !mag_picture_marker_available());
        engine->shutdown(engine->user);
    }
    for (bool throws : {false, true}) {
        fixture_register(&sdk);
        source = picture(320, 180);
        mag_picture_marker_set_provider([](void* user, MagPictureMarker* out) {
            if (*static_cast<bool*>(user)) throw 1;
            out->radius = -1;
            return true;
        }, &throws);
        flip("pipeline present ");
        assert(shown == source && !mag_picture_marker_available());
        flip("present ");
        mag_picture_marker_set_provider(nullptr, nullptr);
        engine->shutdown(engine->user);
    }
    auto incomplete = sdk;
    incomplete.draw = nullptr;
    fixture_register(&incomplete);
    assert(engine == &incomplete && !mag_picture_marker_available());
    fixture_register(nullptr);
    assert(!engine && !mag_picture_marker_available());
}
