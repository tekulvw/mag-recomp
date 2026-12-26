// The same picture, shader and pixel checks on Metal and Vulkan.
#include "picture_marker_gpu.h"
#include "mag_picture_marker.h"

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>

static void check(bool ok, const char* label) {
    if (!ok) {
        std::fprintf(stderr, "FAIL marker: %s\n", label);
        std::exit(1);
    }
}

static bool provide(void* user, MagPictureMarker* out) {
    int style = *static_cast<int*>(user);
    if (style < 0) return false;
    *out = {.25f, .625f, 1.f / 6, u32(style), {1, 0, 0, 1}};
    return true;
}

// Only the scale adapter's outgoing registration is renamed in the test.
// Exercise the very table installed in the engine, including its shutdown.
static const rsx_draw_backend* installed;
extern "C" void marker_capture_backend(const rsx_draw_backend* backend) {
    installed = backend;
    rsx_draw_engine_set_backend(backend);
}

const rsx_draw_backend* test_picture_marker(const rsx_draw_backend* native, u32 percent, void (*read_display)(u8*)) {
    const auto* b = installed;
    check(b && b->present != native->present, "marker registered");
    void* u = b->user;
    constexpr u32 w = marker_width, h = marker_height;
    const u32 pw = w * percent / 100, ph = h * percent / 100;
    using Pixels = std::vector<u8>;
    Pixels seed(w * h * 4);
    for (u32 i = 0; i < w * h; ++i) {
        seed[i * 4] = 60 + i % w;
        seed[i * 4 + 1] = 110 + i / w;
        seed[i * 4 + 2] = 130;
        seed[i * 4 + 3] = 255;
    }
    const u32 source = b->color_target_create(u, RSX_BE_FMT_R8G8B8A8, w, h, seed.data(), w * 4);
    const u32 dest = b->color_target_create(u, RSX_BE_FMT_R8G8B8A8, w, h, nullptr, 0);
    const u32 depth = b->depth_target_create(u, w, h);
    check(source && dest && depth, "test targets");
    const auto read = [&](u32 handle) {
        Pixels pixels(pw * ph * 4);
        native->readback(u, handle, 0, 0, pw, ph, pixels.data(), pw * 4);
        return pixels;
    };
    const Pixels original = read(source);
    check(original[0] == 60 && original[1] == 110 && original.back() == 255, "physical source");
    rsx_vertex_layout_plan layout{};
    layout.mask = layout.count = 1;
    layout.stride = 16;
    rsx_be_render_state state{};
    state.color_mask = 0xffffffffu;
    const u32 pipe = b->pipeline_create(u,
        "cbuffer VPConst : register(b0) { float4 colour; };"
        "struct Out { float4 pos : SV_Position; float4 c : TEXCOORD0; };"
        "Out main(float4 p : ATTR0) { Out o; o.pos = p; o.c = colour; return o; }",
        "float4 main(float4 c : TEXCOORD0) : SV_Target0 { return c; }",
        &state, &layout, 16, RSX_BE_FMT_R8G8B8A8, 1);
    check(pipe != 0, "engine pipeline");
    const float colour[] = {64.f/255, 128.f/255, 191.f/255, 1};
    auto engine_draw = [&](bool reuse) {
        const float vertices[][4] = {{-1,-1,0,1}, {3,-1,0,1}, {-1,3,0,1}};
        b->bind_targets(u, &dest, 1, depth);
        b->bind_pipeline(u, pipe);
        if (!reuse || !b->rebind_vs_constants(u))
            b->bind_vs_constants(u, colour, sizeof colour);
        b->bind_textures(u, nullptr, nullptr, 0);
        b->bind_vertex_textures(u, nullptr, nullptr, 0);
        b->set_viewport(u, 0, 0, w, h);
        b->set_scissor(u, 0, 0, w, h);
        b->draw(u, RSX_TOPOLOGY_TRIANGLES, vertices, 3, 16, nullptr, 0);
    };
    Pixels display(original.size()), baseline, reference;
    int style;
    mag_picture_marker_set_provider(provide, &style);
    for (style = -1; style <= 2; ++style) {
        // Leave a mergeable pass open. A flip can be followed by a draw
        // whose constants the engine believes are still resident.
        engine_draw(false);
        engine_draw(true);
        b->present(u, source);
        check(mag_picture_marker_available(), "pipeline ready at first flip");
        const float black[4] = {0, 0, 0, 1};
        b->clear_color(u, dest, black);
        engine_draw(true);
        b->submit_and_wait(u, RSX_BE_FLUSH_GUEST_REFERENCE);
        const Pixels after = read(dest);
        if (style < 0) reference = after;
        check(after[0] == 64 && after[1] == 128 && after[2] == 191 && after == reference,
              "next engine draw matches the unmarked flip");
        check(read(source) == original, "source byte-identical");
        read_display(display.data());
        if (style < 0) {
            baseline = display;
            check(baseline == original, "hidden flip matches the picture");
            continue;
        }

        const float cx = pw * .25f, cy = ph * .625f, r = ph / 6.f;
        auto red = [&](float x, float y) {
            const u8* p = &display[4 * (u32(cy + y) * pw + u32(cx + x))];
            return p[0] > 220 && p[1] < 40 && p[2] < 40;
        };
        check(red(.707f * r, .707f * r), "ring on diagonal");
        check(red(0, 0) == (style == 1), "centre dot");
        check(red(r, 0) == (style != 2), "broken ring gap");
        unsigned dark = 0;
        for (u32 y = 0; y < ph; ++y) for (u32 x = 0; x < pw; ++x) {
            const auto i = (y * pw + x) * 4;
            const float d = std::hypot(x + .5f - cx, y + .5f - cy);
            if (std::abs(d - r) > .2f * r + 1 && (style != 1 || d > .35f * r + 1))
                check(!std::memcmp(&baseline[i], &display[i], 4), "untouched background");
            else if (display[i] < 30 && display[i+1] < 30 && display[i+2] < 30)
                ++dark;
        }
        check(dark > 10, "dark outline");
    }
    mag_picture_marker_set_provider(nullptr, nullptr);
    b->pipeline_release(u, pipe);
    b->color_target_release(u, dest);
    b->color_target_release(u, source);
    b->depth_target_release(u, depth);
    std::printf("picture marker %u%%: 0 failures\n", percent);
    return b;
}
