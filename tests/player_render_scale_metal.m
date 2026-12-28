/* Synthetic headless GPU regression. No game programs, assets or window.
 * Compile with the SDK include and libs/video directories on the include path,
 * plus player_render_scale.cpp and the SDK's shader translation dependencies.
 * Run once per supported percentage: 100, 150, 200 and 300.
 * Removing physical target/viewport scaling must fail the dimension and
 * diagonal-detail checks; breaking logical coordinates must fail ROI checks. */
#include "rsx_metal_backend.m"
#include "player_render_scale.h"
#include <math.h>

u8* vm_base;
u32 ppu_vm_size;
int g_resv_store_active;
/* Standalone linkage only: this fixture has no guest CPU or guest writes. */
void ppu_resv_break_store(uint64_t address) { (void)address; abort(); }
void ps3_ww_report_inline(uint32_t address, uint64_t value, int width)
{ (void)address; (void)value; (void)width; abort(); }
u32 cellGcmResolveLocated(int local, u32 offset) { (void)local; return offset; }
/* Large enough to be scaled: targets of at most 64x64 keep their size. */
#define GUEST 72u
#define LARGEST (GUEST * 3u)
static int checks, failures;
#define CHECK(value, label) do { checks++; if (!(value)) { \
    failures++; fprintf(stderr, "FAIL %s\n", label); } } while (0)

static const char* vertex_shader =
    "struct Input { float4 position : ATTR0; };"
    "float4 main(Input v) : SV_Position { return v.position; }";
static const char* fragment_shader =
    "float4 main() : SV_Target0 { return float4(1,1,1,1); }";
static const char* position_fragment_shader =
    "struct PSInput { float4 position : SV_Position; };"
    "float4 main(PSInput input) : SV_Target0 {"
    "return float4(input.position.x/72.0,input.position.y/72.0,0,1); }";

static u32 depth_pipeline(const rsx_draw_backend* backend, const char* fragment)
{
    rsx_vertex_layout_plan layout = {0};
    layout.mask = 1; layout.count = 1; layout.stride = 16;
    rsx_be_render_state state = {0};
    state.color_mask = 0xffffffffu;
    state.depth_test = 1; state.depth_write = 1; state.depth_func = 0x207;
    u32 pipeline = backend->pipeline_create(backend->user, vertex_shader,
        fragment, &state, &layout, 16, RSX_BE_FMT_R8G8B8A8, 1);
    CHECK(pipeline != 0, "real translated synthetic triangle pipeline");
    return pipeline;
}

static int render_triangle(const rsx_draw_backend* backend, u32 color, u32 depth)
{
    const u32 pipeline = depth_pipeline(backend, fragment_shader);
    if (!pipeline) return 0;
    const float black[4] = {0, 0, 0, 1};
    /* The sloping edge crosses subpixels hidden by nearest scaling. */
    const float triangle[3][4] = {
        {-0.91f, -0.87f, 0.25f, 1}, {0.79f, -0.87f, 0.25f, 1},
        {-0.91f, 0.83f, 0.25f, 1}
    };
    backend->clear_color(backend->user, color, black);
    backend->clear_depth_stencil(backend->user, depth, 3, 1, 0);
    backend->bind_targets(backend->user, &color, 1, depth);
    backend->bind_pipeline(backend->user, pipeline);
    backend->set_viewport(backend->user, 0, 0, GUEST, GUEST);
    backend->set_scissor(backend->user, 0, 0, GUEST, GUEST);
    backend->draw(backend->user, RSX_TOPOLOGY_TRIANGLES, triangle, 3, 16, NULL, 0);
    backend->submit_and_wait(backend->user, RSX_BE_FLUSH_GUEST_REFERENCE);
    CHECK(s_eng_checked_completed && !atomic_load(&s_eng_checked_failed),
          "GPU triangle submission completed successfully");
    backend->pipeline_release(backend->user, pipeline);
    return 1;
}

static void copy_physical_rgba(u32 handle, u8* pixels, u32 extent)
{
    id<MTLTexture> texture = eng_obj(handle);
    CHECK(eng_prepare_cpu_read(texture, 1), "physical GPU texture ready for reading");
    [texture getBytes:pixels bytesPerRow:extent * 4
          fromRegion:MTLRegionMake2D(0, 0, extent, extent) mipmapLevel:0];
}

static void fragment_coordinates(const rsx_draw_backend* backend, u32 color,
                                 u32 depth, u32 extent)
{
    rsx_vertex_layout_plan layout = {0};
    layout.mask = 1; layout.count = 1; layout.stride = 16;
    rsx_be_render_state state = {0};
    state.color_mask = 0xffffffffu;
    u32 pipeline = backend->pipeline_create(backend->user, vertex_shader,
        position_fragment_shader, &state, &layout, 16, RSX_BE_FMT_R8G8B8A8, 1);
    CHECK(pipeline != 0, "fragment-window-coordinate pipeline");
    if (!pipeline) return;
    const float fullscreen[3][4] = {{-1,-1,0,1}, {3,-1,0,1}, {-1,3,0,1}};
    backend->bind_targets(backend->user, &color, 1, depth);
    backend->bind_pipeline(backend->user, pipeline);
    backend->set_viewport(backend->user, 0, 0, GUEST, GUEST);
    backend->set_scissor(backend->user, 0, 0, GUEST, GUEST);
    backend->draw(backend->user, RSX_TOPOLOGY_TRIANGLES, fullscreen, 3, 16, NULL, 0);
    backend->submit_and_wait(backend->user, RSX_BE_FLUSH_GUEST_REFERENCE);
    static u8 pixels[LARGEST * LARGEST * 4]; copy_physical_rgba(color, pixels, extent);
    int good = 1;
    for (u32 y = 0; y < extent; y++) for (u32 x = 0; x < extent; x++) {
        const u8* pixel = pixels + (y * extent + x) * 4;
        /* SV_Position remains in logical guest coordinates at each added
         * sample, rather than reporting the larger physical target size. */
        good &= fabsf(pixel[0] - (x + .5f) * 255 / extent) <= 1;
        good &= fabsf(pixel[1] - (y + .5f) * 255 / extent) <= 1;
    }
    CHECK(good, "fragment window coordinates preserve logical fractional sample positions");
    backend->pipeline_release(backend->user, pipeline);
}

static void logical_readback(const rsx_draw_backend* backend, u32 color, u32 depth)
{
    /* Both pins lack rectangle clears. As on Vulkan, draw the logical
     * rectangle with a scissor and write colour and depth together. */
    const u32 pipeline = depth_pipeline(backend,
        "float4 main() : SV_Target0 { return float4(1,0,0,1); }");
    if (!pipeline) return;
    const float blue[4] = {0, 0, 1, 1};
    const float fullscreen[3][4] = {{-1,-1,.25f,1}, {3,-1,.25f,1}, {-1,3,.25f,1}};
    backend->clear_color(backend->user, color, blue);
    backend->clear_depth_stencil(backend->user, depth, 3, .75f, 0);
    backend->bind_targets(backend->user, &color, 1, depth);
    backend->bind_pipeline(backend->user, pipeline);
    backend->set_viewport(backend->user, 0, 0, GUEST, GUEST);
    backend->set_scissor(backend->user, 1, 1, 1, 2);
    backend->draw(backend->user, RSX_TOPOLOGY_TRIANGLES, fullscreen, 3, 16, NULL, 0);
    backend->submit_and_wait(backend->user, RSX_BE_FLUSH_GUEST_REFERENCE);
    backend->pipeline_release(backend->user, pipeline);
    /* Two active RGBA pixels and one untouched padding pixel per row. */
    u8 rows[24]; memset(rows, 0x39, sizeof rows);
    backend->readback(backend->user, color, 1, 1, 2, 2, rows, 12);
    int good = 1;
    for (u32 row = 0; row < 2; row++) {
        const u8 expected[8] = {255, 0, 0, 255, 0, 0, 255, 255};
        good &= memcmp(rows + row * 12, expected, 8) == 0;
        for (u32 pad = 8; pad < 12; pad++) good &= rows[row * 12 + pad] == 0x39;
    }
    CHECK(good, "logical offset color ROI and padded output rows");
    float z[6] = {-9, -9, -9, -9, -9, -9};
    CHECK(backend->depth_readback(backend->user, depth, 1, 1, 2, 2, z, 12) == 0,
          "logical depth ROI succeeds");
    CHECK(fabsf(z[0] - .25f) < 1e-6 && fabsf(z[1] - .75f) < 1e-6 &&
          fabsf(z[3] - .25f) < 1e-6 && fabsf(z[4] - .75f) < 1e-6 &&
          z[2] == -9 && z[5] == -9, "logical depth ROI preserves values and padding");
}

/* Full-target and sloping draws into a target of at most 64x64 with `depth`
 * bound behind it. Without `use_depth`, depth and stencil are off, as in the
 * exposure steps. */
static void draw_small(const rsx_draw_backend* backend, u32 size, u32 depth, int use_depth,
                       u8* whole, u8* slope)
{
    rsx_vertex_layout_plan layout = {0};
    layout.mask = 1; layout.count = 1; layout.stride = 16;
    rsx_be_render_state state = {0};
    state.color_mask = 0xffffffffu;
    if (use_depth) { state.depth_test = 1; state.depth_write = 1; state.depth_func = 0x207; }
    const u32 pipeline = backend->pipeline_create(backend->user, vertex_shader,
        fragment_shader, &state, &layout, 16, RSX_BE_FMT_R8G8B8A8, 1);
    CHECK(pipeline != 0, "small-target pipeline");
    if (!pipeline) return;
    const u32 small = backend->color_target_create(backend->user, RSX_BE_FMT_R8G8B8A8, size, size, NULL, 0);
    CHECK([eng_obj(small) width] == size && [eng_obj(small) height] == size, "a small target keeps its size");
    const float black[4] = {0, 0, 0, 1};
    const float shapes[2][3][4] = {
        {{-1,-1,.5f,1}, {3,-1,.5f,1}, {-1,3,.5f,1}},
        {{-0.91f,-0.87f,.5f,1}, {0.79f,-0.87f,.5f,1}, {-0.91f,0.83f,.5f,1}}};
    for (int shape = 0; shape < 2; shape++) {
        backend->clear_color(backend->user, small, black);
        backend->bind_targets(backend->user, &small, 1, depth);
        backend->bind_pipeline(backend->user, pipeline);
        backend->set_viewport(backend->user, 0, 0, size, size);
        backend->set_scissor(backend->user, 0, 0, size, size);
        backend->draw(backend->user, RSX_TOPOLOGY_TRIANGLES, shapes[shape], 3, 16, NULL, 0);
        backend->submit_and_wait(backend->user, RSX_BE_FLUSH_GUEST_REFERENCE);
        CHECK(s_eng_checked_completed && !atomic_load(&s_eng_checked_failed), "GPU small-target submission completed");
        copy_physical_rgba(small, shape ? slope : whole, size);
    }
    backend->color_target_release(backend->user, small);
    backend->pipeline_release(backend->user, pipeline);
}

/* Small targets (an exposure chain's steps) keep the game's size at every
 * scale, with the larger, scaled depth target bound behind them. With depth off
 * they come out as on the native backend and leave the depth alone. The depth
 * is 0, so a depth test would reject the draws. */
static void small_targets(const rsx_draw_backend* backend, u32 depth)
{
    static float before[GUEST * GUEST], after[GUEST * GUEST];
    static u8 whole[64 * 64 * 4], slope[64 * 64 * 4], native_whole[64 * 64 * 4], native_slope[64 * 64 * 4];
    const u32 plain = s_engine_backend.depth_target_create(NULL, GUEST, GUEST);
    s_engine_backend.clear_depth_stencil(NULL, plain, 3, 0, 0);
    backend->clear_depth_stencil(backend->user, depth, 3, 0, 0);
    CHECK(backend->depth_readback(backend->user, depth, 0, 0, GUEST, GUEST, before, GUEST * 4) == 0 &&
          before[0] == 0, "depth before the small draws");
    static const u32 sizes[] = {1, 2, 16, 64};
    for (unsigned i = 0; i < sizeof sizes / sizeof *sizes; i++) {
        const size_t bytes = (size_t)sizes[i] * sizes[i] * 4u;
        memset(whole, 0x39, sizeof whole); memset(native_slope, 0x39, sizeof native_slope);
        draw_small(backend, sizes[i], depth, 0, whole, slope);
        draw_small(&s_engine_backend, sizes[i], plain, 0, native_whole, native_slope);
        int white = 1;
        for (size_t k = 0; k < bytes; k++) white &= whole[k] == 255;
        CHECK(white, "a small target is drawn whole, first row and column included");
        CHECK(!memcmp(whole, native_whole, bytes) && !memcmp(slope, native_slope, bytes),
              "a small target matches the native backend");
    }
    CHECK(backend->depth_readback(backend->user, depth, 0, 0, GUEST, GUEST, after, GUEST * 4) == 0 &&
          !memcmp(before, after, sizeof before), "small draws without depth leave the depth target alone");
    /* The backend really draws with that depth target, not with one of its own:
     * with depth writes on, the same pair changes its first 64x64 texels only. */
    draw_small(backend, 64, depth, 1, whole, slope);
    CHECK(backend->depth_readback(backend->user, depth, 0, 0, GUEST, GUEST, after, GUEST * 4) == 0 &&
          after[0] == .5f && after[GUEST * GUEST - 1] == 0, "the scaled depth target is the one attached");
    s_engine_backend.depth_target_release(NULL, plain);
}

int main(int argc, char** argv)
{
    @autoreleasepool {
        if (argc != 2) { fprintf(stderr, "usage: test percentage\n"); return 2; }
        const unsigned percent = (unsigned)strtoul(argv[1], NULL, 10);
        const u32 extent = percent == 100 || percent == 150 || percent == 200 || percent == 300
                           ? GUEST * percent / 100 : 0;
        if (!extent) return 2;
        s_dev = MTLCreateSystemDefaultDevice();
        CHECK(s_dev != nil, "Metal device available"); if (!s_dev) return 1;
        s_queue = [s_dev newCommandQueue]; s_guest_shaders = 1;
        s_headless = 1;
        CHECK(s_engine_backend.init(NULL, GUEST, GUEST) == 0, "native backend initializes");
        u32 native_color = s_engine_backend.color_target_create(NULL,
            RSX_BE_FMT_R8G8B8A8, GUEST, GUEST, NULL, 0);
        u32 native_depth = s_engine_backend.depth_target_create(NULL, GUEST, GUEST);
        if (!render_triangle(&s_engine_backend, native_color, native_depth)) return 1;
        static u8 native_pixels[GUEST * GUEST * 4]; copy_physical_rgba(native_color, native_pixels, GUEST);
        s_engine_backend.color_target_release(NULL, native_color);
        s_engine_backend.depth_target_release(NULL, native_depth);
        s_engine_backend.shutdown(NULL);

        setenv("MAG_PLAYER_RENDER_SCALE", argv[1], 1);
        const rsx_draw_backend* backend = mag_player_render_backend(&s_engine_backend);
        CHECK(backend != NULL, "player backend available"); if (!backend) return 1;
        CHECK((backend == &s_engine_backend) == (percent == 100), "native scale preserves identity backend");
        CHECK(backend->init(backend->user, GUEST, GUEST) == 0, "player backend initializes");
        u32 color = backend->color_target_create(backend->user,
            RSX_BE_FMT_R8G8B8A8, GUEST, GUEST, NULL, 0);
        u32 depth = backend->depth_target_create(backend->user, GUEST, GUEST);
        const int physical_size = [eng_obj(color) width] == extent &&
            [eng_obj(color) height] == extent && [eng_obj(depth) width] == extent &&
            [eng_obj(depth) height] == extent;
        CHECK(physical_size, "actual color and depth GPU target dimensions");
        if (!physical_size) return 1;
        if (!render_triangle(backend, color, depth)) return 1;
        static u8 pixels[LARGEST * LARGEST * 4]; copy_physical_rgba(color, pixels, extent);
        unsigned lit = 0, detail = 0;
        for (u32 y = 0; y < extent; y++) for (u32 x = 0; x < extent; x++) {
            lit += pixels[(y * extent + x) * 4] > 127;
            u32 source = ((y * GUEST / extent) * GUEST + x * GUEST / extent) * 4;
            detail += memcmp(pixels + (y * extent + x) * 4, native_pixels + source, 4) != 0;
        }
        CHECK(lit > 0 && lit < extent * extent, "triangle covers a proper subset of target");
        CHECK(percent == 100 ? detail == 0 : detail > 0,
              "higher resolution rasterizes diagonal detail absent from nearest-scaled native image");
        fragment_coordinates(backend, color, depth, extent);
        logical_readback(backend, color, depth);
        small_targets(backend, depth);
        backend->color_target_release(backend->user, color);
        backend->depth_target_release(backend->user, depth);
        backend->shutdown(backend->user);
        printf("render scale %u%%: physical %ux%u, lit %u, new-detail %u; %d checks, %d failures\n",
               percent, extent, extent, lit, detail, checks, failures);
        return failures ? 1 : 0;
    }
}
