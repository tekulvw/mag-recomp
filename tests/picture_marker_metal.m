// Only the headless texture and engine table. Never initialize AppKit or a window.
#include "rsx_metal_backend.m"
#include "picture_marker_gpu.h"

u8* vm_base;
u32 ppu_vm_size;
int g_resv_store_active;
void ppu_resv_break_store(uint64_t address) { (void)address; abort(); }
void ps3_ww_report_inline(uint32_t address, uint64_t value, int width)
{ (void)address; (void)value; (void)width; abort(); }
u32 cellGcmResolveLocated(int local, u32 offset) { (void)local; return offset; }

static void display_rgba(u8* out) {
    marker_wait_for_show(s_pt);
    [s_offscreen getBytes:out bytesPerRow:s_width * 4
               fromRegion:MTLRegionMake2D(0, 0, s_width, s_height) mipmapLevel:0];
    // The headless Metal drawable is BGRA8.
    for (u32 i = 0; i < s_width * s_height * 4; i += 4) {
        u8 blue = out[i];
        out[i] = out[i + 2];
        out[i + 2] = blue;
    }
}

int main(int argc, char** argv) {
    @autoreleasepool {
        if (argc != 2) return 2;
        const u32 percent = (u32)atoi(argv[1]);
        setenv("MAG_PLAYER_RENDER_SCALE", argv[1], 1);
        setenv("MAG_GUN_AIM_MARKER", "1", 1);
        s_headless = s_guest_shaders = 1;
        s_dev = MTLCreateSystemDefaultDevice();
        if (!s_dev) { fprintf(stderr, "No Metal device\n"); return 1; }
        s_queue = [s_dev newCommandQueue];
        s_width = marker_width;
        s_height = marker_height;
        if (!s_queue || create_depth() || create_placeholders()) return 1;
        s_width = marker_width * percent / 100;
        s_height = marker_height * percent / 100;
        if (create_offscreen()) return 1;
        s_eng_pt_start = eng_pt_start;
        mag_picture_marker_set_backend(&s_engine_backend);
        if (s_engine_backend.init(NULL, s_width, s_height)) return 1;
        if (!!s_pt != rsx_present_thread_requested() ||
            !!s_encq.running != !!atoi(getenv("PS3RECOMP_RSX_ENCODE_THREAD") ?: "0")) return 1;
        const bool fxaa = !strcmp(getenv("PS3_AA") ?: "", "fxaa");
        const rsx_draw_backend* b = test_picture_marker(&s_engine_backend, percent, display_rgba, fxaa);
        const int failed = atomic_load(&s_eng_checked_failed) || (fxaa && !s_eng_fxaa_tex);
        b->shutdown(b->user);
        return failed;
    }
}
