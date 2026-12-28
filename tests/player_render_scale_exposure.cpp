// The rendering-resolution adapter under a measurement chain like the game's exposure: a scene
// point-sampled into 64x64, halved step by step to 1x1 and copied from its middle. Each halving
// draws a rectangle moved right and down by half a pixel of its target and averages four point
// samples one source pixel apart, which at the game's size places every sample exactly. The
// backend is a small CPU rasteriser with one float per pixel, new targets zero as on the GPU.
// The measurement must not depend on the rendering resolution. Everything here is synthetic.
#include "libs/video/rsx_draw_engine.h"
#include <cassert>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <unordered_map>
#include <vector>
extern "C" const rsx_draw_backend *mag_player_render_backend(const rsx_draw_backend *);
extern "C" void rsx_draw_engine_set_backend(const rsx_draw_backend *) {}

struct Surface { u32 w, h; std::vector<float> pixels; std::vector<bool> drawn; };
static std::unordered_map<u32, Surface> surfaces;
static u32 next_handle = 1, target, depth_target;
static double view[4];
static u32 clip[4];

// One full-screen rectangle: moved by `shift` of the target's width and height, averaging point
// samples `step` apart in the source (0: one sample). `middle` samples the source's centre.
struct Pass { u32 source; double shift_x, shift_y, step; bool middle; };

static u32 create(void *, rsx_be_format format, u32 w, u32 h, const void *seed, u32 pitch) {
    assert(format == RSX_BE_FMT_R32F);
    Surface s{w, h, std::vector<float>((size_t)w * h), std::vector<bool>((size_t)w * h)};
    if (seed) for (u32 y = 0; y < h; y++) std::memcpy(&s.pixels[(size_t)y * w], (const u8 *)seed + (size_t)y * pitch, w * 4);
    surfaces[next_handle] = std::move(s);
    return next_handle++;
}
static u32 create_depth(void *user, u32 w, u32 h) { return create(user, RSX_BE_FMT_R32F, w, h, nullptr, 0); }
static void release(void *, u32) {}
static void clear_depth(void *, u32, u32, float, u8) {}
static u32 same(void *, u32 handle, u32, u32) { return handle; }
static u32 pipeline(void *, const char *, const char *, const rsx_be_render_state *, const rsx_vertex_layout_plan *, u32, rsx_be_format, u32) { static u32 next = 1; return next++; }
static void bind_pipeline(void *, u32) {}
static void bind(void *, const u32 *handles, u32 count, u32 depth) { assert(count == 1); target = handles[0]; depth_target = depth; }
static void viewport(void *, float x, float y, float w, float h) { view[0] = x; view[1] = y; view[2] = w; view[3] = h; }
static void scissor(void *, u32 x, u32 y, u32 w, u32 h) { clip[0] = x; clip[1] = y; clip[2] = w; clip[3] = h; }
static float point(const Surface &s, double u, double v) {
    // A sample exactly between two pixels takes the higher one.
    const auto pick = [](double at, u32 n) { return (size_t)std::fmin(n - 1., std::fmax(0., std::floor(at * n + 1e-9))); };
    return s.pixels[pick(v, s.h) * s.w + pick(u, s.w)];
}
static void draw(void *, rsx_topology, const void *data, u32, u32, const u32 *, u32) {
    const Pass &pass = *(const Pass *)data;
    Surface &out = surfaces.at(target);
    const Surface &in = surfaces.at(pass.source);
    const Surface &depth = surfaces.at(depth_target);
    assert(depth.w >= out.w && depth.h >= out.h);
    for (u32 y = clip[1]; y < clip[1] + clip[3]; y++) for (u32 x = clip[0]; x < clip[0] + clip[2]; x++) {
        double u = (x + .5 - view[0]) / view[2] - pass.shift_x, v = (y + .5 - view[1]) / view[3] - pass.shift_y;
        if (u < -1e-9 || v < -1e-9 || u >= 1 || v >= 1) continue;   // outside the moved rectangle
        if (pass.middle) u = v = .5;
        const double s = pass.step;
        out.pixels[(size_t)y * out.w + x] = s ? (point(in, u, v) + point(in, u + s, v) + point(in, u, v + s) + point(in, u + s, v + s)) / 4
                                              : point(in, u, v);
        out.drawn[(size_t)y * out.w + x] = true;
    }
}
static void readback(void *, u32 handle, u32 x, u32 y, u32 w, u32 h, void *out, u32 pitch) {
    const Surface &s = surfaces.at(handle);
    for (u32 row = 0; row < h; row++) std::memcpy((u8 *)out + (size_t)row * pitch, &s.pixels[(size_t)(y + row) * s.w + x], w * 4);
}
static int depth_readback(void *, u32, u32, u32, u32, u32, float *, u32) { return 0; }

constexpr u32 scene_w = 320, scene_h = 180;
static float measure(const rsx_draw_backend *b, const std::vector<float> &scene, bool *all_drawn) {
    *all_drawn = true;
    u32 source = b->color_target_create(nullptr, RSX_BE_FMT_R32F, scene_w, scene_h, scene.data(), scene_w * 4);
    // The draw engine's depth target is display-sized and bound with every draw.
    const u32 depth = b->depth_target_create(nullptr, 1280, 720);
    // As in the game: the world is drawn with depth, the measurement without.
    rsx_be_render_state world = {}, step_state = {};
    world.depth_test = world.depth_write = 1;
    const u32 world_pipeline = b->pipeline_create(nullptr, "", "", &world, nullptr, 0, RSX_BE_FMT_R32F, 1);
    const u32 step_pipeline = b->pipeline_create(nullptr, "", "", &step_state, nullptr, 0, RSX_BE_FMT_R32F, 1);
    b->bind_targets(nullptr, &source, 1, depth);
    b->bind_pipeline(nullptr, world_pipeline);
    const auto run = [&](u32 size, double shift_x, double shift_y, double step, bool middle) {
        const u32 t = b->color_target_create(nullptr, RSX_BE_FMT_R32F, size, size, nullptr, 0);
        const Pass pass{b->surface_view(nullptr, source, 0, 0), shift_x, shift_y, step, middle};
        b->bind_targets(nullptr, &t, 1, depth);
        b->bind_pipeline(nullptr, step_pipeline);
        b->set_viewport(nullptr, 0, 0, (float)size, (float)size);
        b->set_scissor(nullptr, 0, 0, size, size);
        b->draw(nullptr, RSX_TOPOLOGY_TRIANGLES, &pass, 4, sizeof pass, nullptr, 0);
        for (const bool drawn : surfaces.at(t).drawn) *all_drawn = *all_drawn && drawn;
        source = t;
    };
    run(64, .5 / scene_w, .5 / scene_h, 0, false);
    for (u32 size = 32; size; size /= 2) run(size, .5 / size, .5 / size, .5 / size, false);
    run(1, 0, 0, 0, true);
    float value = -1;
    b->readback(nullptr, source, 0, 0, 1, 1, &value, 4);
    return value;
}

int main(int argc, char **argv) {
    assert(argc == 2);
    setenv("MAG_PLAYER_RENDER_SCALE", argv[1], 1);
    rsx_draw_backend base = {};
    base.color_target_create = create; base.color_target_release = release;
    base.depth_target_create = create_depth; base.depth_target_release = release; base.texture_release = release;
    base.clear_depth_stencil = clear_depth; base.surface_view = same; base.pipeline_create = pipeline; base.bind_pipeline = bind_pipeline;
    base.bind_targets = bind; base.set_viewport = viewport; base.set_scissor = scissor; base.draw = draw;
    base.readback = readback; base.depth_readback = depth_readback;
    const rsx_draw_backend *scaled = mag_player_render_backend(&base);
    int failures = 0;
    for (const int kind : {0, 1, 2}) {   // even, a bright band above a dark ground, a bright middle
        std::vector<float> scene((size_t)scene_w * scene_h);
        for (u32 y = 0; y < scene_h; y++) for (u32 x = 0; x < scene_w; x++) {
            const float dx = x / (scene_w - 1.f) - .5f, dy = y / (scene_h - 1.f) - .5f;
            scene[(size_t)y * scene_w + x] = (kind == 0 ? .5f : kind == 1 ? (y < 80 ? 2.f : .15f) : .1f + 2 * std::exp(-12 * (dx * dx + dy * dy)))
                                             * (1 + .1f * (float)((x * 7 + y * 13) % 11) / 11);
        }
        bool drawn = false, reference_drawn = false;
        const float reference = measure(&base, scene, &reference_drawn), value = measure(scaled, scene, &drawn);
        assert(reference_drawn && reference > 0);
        const bool good = drawn && std::fabs(value / reference - 1) < .01f;
        failures += !good;
        std::printf("%s%% scene %d: %.4f, at the game's size %.4f, every pixel drawn: %s%s\n", argv[1], kind, value, reference,
                    drawn ? "yes" : "no", good ? "" : "  FAILED");
    }
    return failures ? 1 : 0;
}
