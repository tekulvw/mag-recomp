// Shared by the two opt-in headless SDK fixtures.
#pragma once
#include "libs/video/rsx_draw_engine.h"
#include <stdbool.h>
enum { marker_width = 160, marker_height = 96 };
#ifdef __cplusplus
extern "C" {
#endif
const rsx_draw_backend* test_picture_marker(const rsx_draw_backend* native, u32 percent, void (*read_display)(u8*), bool fxaa);
#ifdef __cplusplus
}
#else
#include <time.h>
// Wait for this particular frame before reading the headless display image.
// The Vulkan reader also waits for GPU completion after the show submission.
static void marker_wait_for_show(rsx_present_thread* pt) {
    static uint64_t frame;
    if (!pt) return;
    ++frame;
    for (int i = 0; i < 5000; ++i) {
        rsx_present_thread_stats stats;
        rsx_present_thread_get_stats(pt, &stats);
        if (stats.presented == frame) return;
        if (stats.stage_failed || stats.show_failed || stats.dropped) break;
        const struct timespec delay = {0, 1000000};
        nanosleep(&delay, NULL);
    }
    fprintf(stderr, "FAIL marker frame did not reach display\n");
    exit(1);
}
#endif
