/* Synthetic headless GPU regression for the rendering-resolution adapter on
 * the Vulkan backend. No game programs, assets or window. Build it as
 * tests/test_player_render_scale_vulkan.py does: this file includes the SDK's
 * rsx_vulkan_backend.c with its draw engine registration renamed to the
 * marker's (as cmake/MagRenderScale.cmake renames it), and links
 * player_render_scale.cpp built with MAG_PLAYER_RENDER_SCALE_VULKAN=1.
 * Run once per supported percentage: 100, 150, 200 and 300.
 *
 * It checks what PR #245 learned on Metal, on Vulkan: the physical target
 * sizes and added raster detail; fragment window positions in guest units;
 * guest-unit writes, scissors and colour/depth readbacks; small targets kept
 * at their size, drawn whole with the scaled depth target behind them and depth
 * off; a depth target read as A8R8G8B8
 * words through a view on the physical grid; and the present reaching a
 * display image of the enlarged size pixel for pixel. */
#ifdef NDEBUG
#undef NDEBUG
#endif
#define VK_NO_PROTOTYPES
#include <vulkan/vulkan.h>
#include "rsx_vulkan_backend.c"
#include "player_render_scale.h"
#include "picture_marker_gpu.h"
#include <assert.h>
#include <math.h>

u8* vm_base;u32 ppu_vm_size,ppu_hle_inject_base;
u32 cellGcmResolveLocated(int local,u32 offset){(void)local;(void)offset;assert(!"fixture has no guest memory");return 0;}
u32 cellGcmResolveIO(u32 offset){(void)offset;assert(!"fixture has no guest IO");return 0;}
u32 gcm_io_offset_to_ea(u32 offset){(void)offset;assert(!"fixture has no guest IO");return 0;}
void vm_write32(uint32_t a,uint32_t v){(void)a;(void)v;assert(!"fixture cannot publish guest memory");}
void ps3_ms(const char* key){(void)key;}
unsigned long long ps3_ms_now(void){return 0;}
void cellGcm_replay_display_buffers_to_engine(void){}
u32 cellGcm_flip_request_count(void){return 0;}
void cellGcm_fifo_kick_notify(void){}
rsx_frontend_device* rsx_frontend_vulkan_create(const rsx_frontend_vulkan_owner* owner){(void)owner;assert(!"legacy frontend must not be created");return NULL;}
void rsx_frontend_close(rsx_frontend_device* device){assert(!device);}

/* Large enough to be scaled: targets of at most 64x64 keep their size. */
#define GUEST 72u
#define LARGEST (GUEST * 3u)
static int checks, failures;
#define CHECK(value, label) do { checks++; if (!(value)) { \
    failures++; fprintf(stderr, "FAIL %s\n", label); } } while (0)

static const char* vertex_shader =
    "struct Input { float4 position : ATTR0; };\n"
    "float4 main(Input v) : SV_Position { return v.position; }\n";
static const char* white_shader =
    "float4 main() : SV_Target0 { return float4(1,1,1,1); }\n";
static const char* red_shader =
    "float4 main() : SV_Target0 { return float4(1,0,0,1); }\n";
static const char* position_shader =
    "struct PSInput { float4 position : SV_Position; };\n"
    "float4 main(PSInput input) : SV_Target0 {\n"
    "return float4(input.position.x/72.0,input.position.y/72.0,0,1); }\n";

static const float fullscreen[3][4] = {{-1,-1,0.25f,1}, {3,-1,0.25f,1}, {-1,3,0.25f,1}};

static u32 pipeline(const rsx_draw_backend* b, const char* ps, int depth_write)
{
    rsx_vertex_layout_plan layout; memset(&layout, 0, sizeof layout);
    layout.mask = 1; layout.count = 1; layout.stride = 16;
    rsx_be_render_state state; memset(&state, 0, sizeof state);
    state.color_mask = 0xffffffffu;
    state.depth_test = 1; state.depth_write = (u32)depth_write; state.depth_func = 0x207;  /* ALWAYS */
    const u32 p = b->pipeline_create(b->user, vertex_shader, ps, &state, &layout, 16, RSX_BE_FMT_R8G8B8A8, 1);
    CHECK(p != 0, "translated synthetic pipeline");
    return p;
}

static void draw(const rsx_draw_backend* b, u32 pipe, u32 color, u32 depth, const float (*vertices)[4],
                 u32 vx, u32 vy, u32 vw, u32 vh, u32 sx, u32 sy, u32 sw, u32 sh)
{
    b->bind_targets(b->user, &color, 1, depth);
    b->bind_pipeline(b->user, pipe);
    b->set_viewport(b->user, (float)vx, (float)vy, (float)vw, (float)vh);
    b->set_scissor(b->user, sx, sy, sw, sh);
    b->draw(b->user, RSX_TOPOLOGY_TRIANGLES, vertices, 3, 16, NULL, 0);
    b->submit_and_wait(b->user, RSX_BE_FLUSH_GUEST_REFERENCE);
}

/* The physical pixels of an engine image, after everything submitted. */
static void physical_rgba(u32 handle, u8* out)
{
    const vk_eng_obj* o = &s_eobj[handle];
    if (s_bat_on) (void)vk_bat_flush(1);
    vk_device_idle();
    vk_buffer st = {0};
    assert(vk_create_host_buffer(&st, (VkDeviceSize)o->w * o->h * 4u, VK_BUFFER_USAGE_TRANSFER_DST_BIT) == 0);
    assert(vk_begin() == 0);
    vk_barrier_image(o->im.img, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_GENERAL);
    VkBufferImageCopy region = { .imageSubresource = { VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1 },
                                 .imageExtent = { o->w, o->h, 1 } };
    pvkCmdCopyImageToBuffer(s_vk.cmd, o->im.img, VK_IMAGE_LAYOUT_GENERAL, st.buf, 1, &region);
    VkBufferMemoryBarrier hb = { .sType = VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER,
        .srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT, .dstAccessMask = VK_ACCESS_HOST_READ_BIT,
        .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED, .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
        .buffer = st.buf, .offset = 0, .size = VK_WHOLE_SIZE };
    pvkCmdPipelineBarrier(s_vk.cmd, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_HOST_BIT,
                          0, 0, NULL, 1, &hb, 0, NULL);
    assert(vk_sync() == 0);
    vk_invalidate(&st);
    memcpy(out, st.ptr, (size_t)o->w * o->h * 4u);
    vk_destroy_buffer_now(&st);
}

/* The display image the window is blitted from, after the presents so far. */
static void display_rgba(u8* out)
{
    vk_present_wait_gpu();
    vk_device_idle();
    vk_buffer st = {0};
    assert(vk_create_host_buffer(&st, (VkDeviceSize)s_vk.out_w * s_vk.out_h * 4u, VK_BUFFER_USAGE_TRANSFER_DST_BIT) == 0);
    assert(vk_begin() == 0);
    vk_barrier_image(s_vk.color.img, VK_IMAGE_ASPECT_COLOR_BIT, VK_IMAGE_LAYOUT_GENERAL);
    VkBufferImageCopy region = { .imageSubresource = { VK_IMAGE_ASPECT_COLOR_BIT, 0, 0, 1 },
                                 .imageExtent = { s_vk.out_w, s_vk.out_h, 1 } };
    pvkCmdCopyImageToBuffer(s_vk.cmd, s_vk.color.img, VK_IMAGE_LAYOUT_GENERAL, st.buf, 1, &region);
    VkBufferMemoryBarrier hb = { .sType = VK_STRUCTURE_TYPE_BUFFER_MEMORY_BARRIER,
        .srcAccessMask = VK_ACCESS_TRANSFER_WRITE_BIT, .dstAccessMask = VK_ACCESS_HOST_READ_BIT,
        .srcQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED, .dstQueueFamilyIndex = VK_QUEUE_FAMILY_IGNORED,
        .buffer = st.buf, .offset = 0, .size = VK_WHOLE_SIZE };
    pvkCmdPipelineBarrier(s_vk.cmd, VK_PIPELINE_STAGE_TRANSFER_BIT, VK_PIPELINE_STAGE_HOST_BIT,
                          0, 0, NULL, 1, &hb, 0, NULL);
    assert(vk_sync() == 0);
    vk_invalidate(&st);
    memcpy(out, st.ptr, (size_t)s_vk.out_w * s_vk.out_h * 4u);
    vk_destroy_buffer_now(&st);
}

static int render_triangle(const rsx_draw_backend* b, u32 color, u32 depth, u8* pixels)
{
    const u32 p = pipeline(b, white_shader, 1);
    if (!p) return 0;
    /* The sloping edge crosses subpixels hidden by nearest scaling. */
    const float triangle[3][4] = {{-0.91f,-0.87f,0.25f,1}, {0.79f,-0.87f,0.25f,1}, {-0.91f,0.83f,0.25f,1}};
    const float black[4] = {0, 0, 0, 1};
    b->clear_color(b->user, color, black);
    b->clear_depth_stencil(b->user, depth, 3, 1, 0);
    draw(b, p, color, depth, triangle, 0, 0, GUEST, GUEST, 0, 0, GUEST, GUEST);
    physical_rgba(color, pixels);
    b->pipeline_release(b->user, p);
    return 1;
}

/* Full-target and sloping draws with depth and stencil off, as the exposure
 * steps are drawn, into a target of at most 64x64 with `depth` bound behind. */
static void draw_small(const rsx_draw_backend* b, u32 size, u32 depth, u8* whole, u8* slope)
{
    const float black[4] = {0, 0, 0, 1};
    const float triangle[3][4] = {{-0.91f,-0.87f,0.25f,1}, {0.79f,-0.87f,0.25f,1}, {-0.91f,0.83f,0.25f,1}};
    rsx_vertex_layout_plan layout; memset(&layout, 0, sizeof layout);
    layout.mask = 1; layout.count = 1; layout.stride = 16;
    rsx_be_render_state state; memset(&state, 0, sizeof state);
    state.color_mask = 0xffffffffu;
    const u32 p = b->pipeline_create(b->user, vertex_shader, white_shader, &state, &layout, 16, RSX_BE_FMT_R8G8B8A8, 1);
    CHECK(p != 0, "pipeline without depth");
    if (!p) return;
    u32 small = b->color_target_create(b->user, RSX_BE_FMT_R8G8B8A8, size, size, NULL, 0);
    CHECK(s_eobj[small].w == size && s_eobj[small].h == size, "a small target keeps its size");
    b->clear_color(b->user, small, black);
    draw(b, p, small, depth, fullscreen, 0, 0, size, size, 0, 0, size, size);
    CHECK(s_eng_bound.depth == depth, "the depth target reaches the backend as it is");
    CHECK(!s_e2.scratch_depth.view, "the backend draws with that depth target, not with a scratch one");
    physical_rgba(small, whole);
    b->clear_color(b->user, small, black);
    draw(b, p, small, depth, triangle, 0, 0, size, size, 0, 0, size, size);
    physical_rgba(small, slope);
    b->color_target_release(b->user, small);
    b->pipeline_release(b->user, p);
}

static void marker_display(u8* out)
{
    marker_wait_for_show(s_vpt.pt);
    display_rgba(out);
}

int main(int argc, char** argv)
{
    const int marker = argc == 3 && !strcmp(argv[2], "marker");
    if (!marker && argc != 2) { fprintf(stderr, "usage: test percentage\n"); return 2; }
    const unsigned percent = (unsigned)strtoul(argv[1], NULL, 10);
    const u32 extent = percent == 100 || percent == 150 || percent == 200 || percent == 300 ? GUEST * percent / 100 : 0;
    if (!extent) return 2;
    setenv("MAG_PLAYER_RENDER_SCALE", argv[1], 1);
    setenv("PS3RECOMP_VK_WINDOW", "0", 1);
    setenv("PS3RECOMP_VK_GUEST_PROGRAMS", "1", 1);
    setenv("PS3RECOMP_RSX_ENGINE", "dispatch", 1);
    setenv("MAG_GUN_AIM_MARKER", marker ? "1" : "0", 1);
    if (marker) {
        if (rsx_vulkan_backend_init(marker_width, marker_height, "marker synthetic")) return 1;
        assert(s_vk.eng_active && s_g.on);
        assert(s_vk.out_w == marker_width * percent / 100 && s_vk.out_h == marker_height * percent / 100);
        assert(!!s_vpt.pt == rsx_present_thread_requested());
        const char* batch = getenv("PS3RECOMP_VK_BATCHED_ENGINE");
        const char* merge = getenv("PS3RECOMP_VK_MERGE_PASSES");
        const char* reuse = getenv("PS3RECOMP_VK_DESCRIPTOR_REUSE");
        assert(!!s_bat.desc_reuse == (reuse && !strcmp(reuse, "1")));
        assert(!!s_bat_on == (batch && !strcmp(batch, "1")));
        assert(!!s_bat.merge == (merge && !strcmp(merge, "1")));
        test_picture_marker(&s_vk_engine_backend, percent, marker_display, false);
        if (s_bat.desc_reuse) assert(s_bat.sets_reused);
        if (s_bat.merge) assert(s_bat.merged_draws);
        assert(!atomic_load(&s_vk_eng_failed));
        rsx_vulkan_backend_shutdown();
        return 0;
    }
    /* A small display: the backend registers its engine table through the
     * adapter during this init, which also asks for the enlarged present. */
    if (rsx_vulkan_backend_init(GUEST, GUEST, "render scale synthetic")) { fprintf(stderr, "no Vulkan device\n"); return 1; }
    CHECK(s_vk.eng_active && s_g.on, "register-file draw engine with translated programs");
    CHECK(s_vk.out_w == extent && s_vk.out_h == extent && s_vk.color.w == extent && s_vk.color.h == extent,
          "the display image takes the rendering resolution");

    /* Native reference, through the backend's own table. */
    const rsx_draw_backend* native = &s_vk_engine_backend;
    u32 native_color = native->color_target_create(NULL, RSX_BE_FMT_R8G8B8A8, GUEST, GUEST, NULL, 0);
    u32 native_depth = native->depth_target_create(NULL, GUEST, GUEST);
    static u8 native_pixels[GUEST * GUEST * 4];
    if (!render_triangle(native, native_color, native_depth, native_pixels)) return 1;
    native->color_target_release(NULL, native_color);
    native->depth_target_release(NULL, native_depth);

    const rsx_draw_backend* b = mag_player_render_backend(&s_vk_engine_backend);
    CHECK(b != NULL && (b == &s_vk_engine_backend) == (percent == 100), "native scale keeps the backend itself");
    if (!b) return 1;
    CHECK(percent == 100 || (!b->depth_store_z24 && !b->depth_z24_texture),
          "the guest-memory packed-depth shortcut is off while scaled");
    u32 color = b->color_target_create(b->user, RSX_BE_FMT_R8G8B8A8, GUEST, GUEST, NULL, 0);
    u32 depth = b->depth_target_create(b->user, GUEST, GUEST);
    const int physical = s_eobj[color].w == extent && s_eobj[color].h == extent &&
                         s_eobj[depth].w == extent && s_eobj[depth].h == extent;
    CHECK(physical, "color and depth GPU targets at the physical size");
    if (!physical) return 1;

    static u8 pixels[LARGEST * LARGEST * 4];
    if (!render_triangle(b, color, depth, pixels)) return 1;
    unsigned lit = 0, detail = 0;
    for (u32 y = 0; y < extent; y++) for (u32 x = 0; x < extent; x++) {
        lit += pixels[(y * extent + x) * 4] > 127;
        const u32 source = ((y * GUEST / extent) * GUEST + x * GUEST / extent) * 4;
        detail += memcmp(pixels + (y * extent + x) * 4, native_pixels + source, 4) != 0;
    }
    CHECK(lit > 0 && lit < extent * extent, "triangle covers a proper subset of the target");
    CHECK(percent == 100 ? detail == 0 : detail > 0,
          "higher resolution rasterizes diagonal detail absent from the nearest-scaled native image");

    /* The present: the enlarged target reaches the display image as it is. */
    b->present(b->user, color);
    static u8 shown[LARGEST * LARGEST * 4];
    marker_display(shown);
    CHECK(!memcmp(shown, pixels, (size_t)extent * extent * 4u), "the present carries every physical pixel to the display image");

    /* Fragment window positions stay in guest units at each added sample. */
    {
        const u32 p = pipeline(b, position_shader, 0);
        if (p) {
            draw(b, p, color, depth, fullscreen, 0, 0, GUEST, GUEST, 0, 0, GUEST, GUEST);
            physical_rgba(color, pixels);
            int good = 1;
            for (u32 y = 0; y < extent; y++) for (u32 x = 0; x < extent; x++) {
                const u8* px = pixels + (y * extent + x) * 4;
                good &= fabsf(px[0] - (x + .5f) * 255 / extent) <= 1.5f;
                good &= fabsf(px[1] - (y + .5f) * 255 / extent) <= 1.5f;
            }
            CHECK(good, "fragment window coordinates keep logical fractional sample positions");
            b->pipeline_release(b->user, p);
        }
    }

    /* Guest-unit writes, scissors and readbacks, colour and depth. */
    {
        const float blue[4] = {0, 0, 1, 1};
        b->clear_color(b->user, color, blue);
        b->clear_depth_stencil(b->user, depth, 3, .75f, 0);
        const u8 red_rows[2][4] = {{255, 0, 0, 255}, {255, 0, 0, 255}};
        b->color_target_write(b->user, color, 1, 1, 1, 2, red_rows, 4);
        const u32 p = pipeline(b, red_shader, 1);
        if (p) draw(b, p, color, depth, fullscreen, 0, 0, GUEST, GUEST, 1, 1, 1, 2);   /* depth .25 under the write */
        u8 rows[24]; memset(rows, 0x39, sizeof rows);
        b->readback(b->user, color, 1, 1, 2, 2, rows, 12);
        int good = 1;
        for (u32 row = 0; row < 2; row++) {
            const u8 expected[8] = {255, 0, 0, 255, 0, 0, 255, 255};
            good &= memcmp(rows + row * 12, expected, 8) == 0;
            for (u32 pad = 8; pad < 12; pad++) good &= rows[row * 12 + pad] == 0x39;
        }
        CHECK(good, "logical colour write and ROI readback with padded rows");
        float z[6] = {-9, -9, -9, -9, -9, -9};
        CHECK(b->depth_readback(b->user, depth, 1, 1, 2, 2, z, 12) == 0, "logical depth ROI succeeds");
        CHECK(fabsf(z[0] - .25f) < 1e-6 && fabsf(z[1] - .75f) < 1e-6 && fabsf(z[3] - .25f) < 1e-6 &&
              fabsf(z[4] - .75f) < 1e-6 && z[2] == -9 && z[5] == -9,
              "the scissored depth write lands in its guest rectangle; padding untouched");
        if (p) b->pipeline_release(b->user, p);
    }

    /* Small targets (an exposure chain's steps) keep the game's size at every
     * scale, with the larger, scaled depth target bound behind them. With depth
     * off they come out as on the native backend and leave the depth alone. The
     * depth is 0 almost everywhere, so a depth test would reject the draws. */
    {
        static float before[GUEST * GUEST], after[GUEST * GUEST];
        static u8 whole[64 * 64 * 4], slope[64 * 64 * 4], native_whole[64 * 64 * 4], native_slope[64 * 64 * 4];
        const u32 plain = native->depth_target_create(NULL, GUEST, GUEST);
        native->clear_depth_stencil(NULL, plain, 3, 0, 0);
        b->clear_depth_stencil(b->user, depth, 3, 0, 0);
        const u32 p = pipeline(b, red_shader, 1);
        if (p) draw(b, p, color, depth, fullscreen, 0, 0, GUEST, GUEST, 3, 2, 20, 30);
        CHECK(b->depth_readback(b->user, depth, 0, 0, GUEST, GUEST, before, GUEST * 4) == 0, "depth before the small draws");
        CHECK(before[0] == 0 && before[2 * GUEST + 3] == .25f, "depth has two known values");
        static const u32 sizes[] = {1, 2, 16, 64};
        for (unsigned i = 0; i < sizeof sizes / sizeof *sizes; i++) {
            const size_t bytes = (size_t)sizes[i] * sizes[i] * 4u;
            memset(whole, 0x39, sizeof whole); memset(native_slope, 0x39, sizeof native_slope);
            draw_small(b, sizes[i], depth, whole, slope);
            draw_small(native, sizes[i], plain, native_whole, native_slope);
            int white = 1;
            for (size_t k = 0; k < bytes; k++) white &= whole[k] == 255;
            CHECK(white, "a small target is drawn whole, first row and column included");
            CHECK(!memcmp(whole, native_whole, bytes) && !memcmp(slope, native_slope, bytes),
                  "a small target matches the native backend");
        }
        CHECK(b->depth_readback(b->user, depth, 0, 0, GUEST, GUEST, after, GUEST * 4) == 0 &&
              !memcmp(before, after, sizeof before), "small draws without depth leave the depth target alone");
        CHECK(!atomic_load(&s_vk_eng_failed), "no engine failure");
        if (p) b->pipeline_release(b->user, p);
        native->depth_target_release(NULL, plain);
    }

    /* A depth target read as A8R8G8B8 words (a shadow map sampled as
     * colour): the view of its top-left guest rectangle is on the physical grid. */
    if (b->depth_z24_view) {
        const u32 view = b->depth_z24_view(b->user, depth, GUEST, GUEST, 0xE4, 0x85);
        CHECK(view != 0 && s_eobj[view].w == extent && s_eobj[view].h == extent,
              "the depth-as-colour view covers the physical image");
        if (view) { vk_device_idle(); b->texture_release(b->user, view); }
        const u32 part = b->depth_z24_view(b->user, depth, 2, 3, 0xE4, 0x85);
        CHECK(part != 0 && s_eobj[part].w == (2u * percent + 50) / 100 && s_eobj[part].h == (3u * percent + 50) / 100,
              "a partial depth-as-colour view keeps its guest rectangle on the physical grid");
        if (part) { vk_device_idle(); b->texture_release(b->user, part); }
    }

    b->color_target_release(b->user, color);
    b->depth_target_release(b->user, depth);

    /* Shutdown with targets still alive, then a second start: nothing leaks
     * (the validation layer reports it) and small targets work again. */
    for (int run = 0; run < 2; run++) {
        if (run && rsx_vulkan_backend_init(GUEST, GUEST, "render scale synthetic")) { fprintf(stderr, "no second start\n"); return 1; }
        b = mag_player_render_backend(&s_vk_engine_backend);
        static u8 whole[2 * 2 * 4], slope[2 * 2 * 4];
        b->color_target_create(b->user, RSX_BE_FMT_R8G8B8A8, 2, 2, NULL, 0);
        u32 large = b->depth_target_create(b->user, GUEST, GUEST);
        CHECK(s_eobj[large].w == extent, "depth is scaled in each run");
        b->clear_depth_stencil(b->user, large, 3, 0, 0);
        memset(whole, 0, sizeof whole);
        draw_small(b, 2, large, whole, slope);
        CHECK(whole[0] == 255 && whole[12] == 255, "a small target is drawn whole in each run");
        CHECK(!atomic_load(&s_vk_eng_failed), "no engine failure");
        rsx_vulkan_backend_shutdown();
    }
    printf("render scale %u%%: physical %ux%u, lit %u, new-detail %u; %d checks, %d failures\n",
           percent, extent, extent, lit, detail, checks, failures);
    return failures ? 1 : 0;
}
