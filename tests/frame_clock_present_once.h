// Virtual host for the frame clock's loop: tests/test_frame_clock_present_once.py compiles this
// ahead of the actual frame_clock() text of src/main.cpp and frame_clock_present_once.cpp after it.
// Time is simulated, so every run is identical. It models the runtime's flip receipts (a flip the
// FIFO executes is pending until taken; a prepared flip never is), a FIFO (vsync) swapchain whose
// present blocks while its images are all queued, and a guest that renders and flips. It records
// which flip each present showed.
#pragma once
#include "frame_present_policy.h"
#if __has_include("frame_pump_policy.h")
#include "frame_pump_policy.h"
#endif
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <vector>

using DWORD = unsigned long;
using LPVOID = void*;
using ULONGLONG = unsigned long long;
#define WINAPI
#define WINDOW_WIDTH 64
#define WINDOW_HEIGHT 64
#define RSX_BACKEND_NAME "virtual"
#define MAG_WINDOW_TITLE "virtual"

struct Scenario {
    const char* name = "";
    double refresh_hz = 60;         // 0: a present never blocks
    double render_ms = 5;           // guest time per frame
    double walk_ms = 0.5;           // host time to walk one frame's commands
    bool waits_for_flip = true;     // the guest starts a frame when its last flip completed
    bool prepares = false;          // flips by cellGcmSetPrepareFlip: counted, never pending
    double first_flip_at_ms = 0;    // the guest boots until then
    double freeze_at_ms = 1e18;     // the guest stops flipping
    double seconds = 60;
};

struct World {
    Scenario s;
    double t = 0;                   // ms
    std::deque<double> shown_at;    // three images: two may wait behind the one on screen
    double ready_at = 0;
    bool rendering = true, flip_waiting = false;
    struct { unsigned count = 0; bool pending = false; } receipts;
    unsigned long ticks = 0;
    std::vector<unsigned> presents; // presents of each flip, by its count; [0] is before the first
    double last_flip_at = 0, max_delay = 0;   // from a flip's execution to its first present
    std::vector<double> flip_at, first_shown; // by flip count
} w;
struct Stop {};

static void spend(double ms) { w.t += ms; if (w.t > w.s.seconds * 1000) throw Stop{}; }
static void display_present(unsigned flip)
{
    if (w.presents.size() <= flip) w.presents.resize(flip + 1);
    if (flip && !w.presents[flip]) {
        w.max_delay = std::max(w.max_delay, w.t - w.flip_at[flip]);
        w.first_shown.push_back(w.t);
    }
    ++w.presents[flip];
    spend(0.02);
    if (w.s.refresh_hz > 0) {
        const double period = 1000.0 / w.s.refresh_hz;
        while (!w.shown_at.empty() && w.shown_at.front() <= w.t) w.shown_at.pop_front();
        if (w.shown_at.size() >= 2) {
            const double until = w.shown_at.front();
            w.shown_at.pop_front();
            if (until > w.t) spend(until - w.t);
        }
        const double after = w.shown_at.empty() ? w.t : std::max(w.t, w.shown_at.back());
        w.shown_at.push_back((double)((long long)(after / period + 1e-6) + 1) * period);
    }
}

static uint64_t mag_frame_clock_ms() { return (uint64_t)w.t; }
static void cellGcmTickVBlank() { ++w.ticks; spend(0.001); }
static void cellGcmTickFlip()
{
    if (w.s.waits_for_flip && w.flip_waiting) {
        w.flip_waiting = false;
        w.rendering = true;
        w.ready_at = w.t + w.s.render_ms;
    }
}
// One flip per walk at most, as the runtime's walker stops at a flip.
static void cellGcm_rsx_process_fifo()
{
    spend(0.005);
    if (!w.rendering || w.t < w.ready_at || w.t < w.s.first_flip_at_ms || w.t >= w.s.freeze_at_ms) return;
    spend(w.s.walk_ms);
    ++w.receipts.count;
    if (!w.s.prepares) w.receipts.pending = true;
    if (w.flip_at.size() <= w.receipts.count) w.flip_at.resize(w.receipts.count + 1);
    w.flip_at[w.receipts.count] = w.last_flip_at = w.t;
    if (w.s.waits_for_flip) { w.rendering = false; w.flip_waiting = true; }
    else w.ready_at = std::max(w.ready_at + w.s.render_ms, w.t - w.s.render_ms);
}
static void idle_wait(unsigned ms)
{
    double until = w.t + ms;
    if (w.rendering && w.ready_at > w.t) until = std::min(until, w.ready_at);   // the put kick
    spend(std::max(until - w.t, 0.01));
}

/* ---- the names frame_clock() uses ---- */
struct CellGcmFlipReceipt { unsigned flip_count; };
static int cellGcm_take_flip_receipt(CellGcmFlipReceipt* r)
{
    if (!w.receipts.pending) return 0;
    r->flip_count = w.receipts.count;
    w.receipts.pending = false;
    return 1;
}
static void cellGcm_latest_flip_receipt(CellGcmFlipReceipt* r) { r->flip_count = w.receipts.count; }
static void present_guest_frame(const CellGcmFlipReceipt& r) { display_present(r.flip_count); }
struct MagRsxConsumerLease { ~MagRsxConsumerLease() {} };
static bool g_native_consumer = true;
static void cellGcm_fifo_kick_wait(unsigned ms) { idle_wait(ms); }
static void Sleep(unsigned ms) { idle_wait(ms); }
static int rsx_backend_init(int, int, const char*) { return 0; }
static void rsx_backend_present() { display_present(0); }
static int rsx_backend_pump() { spend(0.02); return 0; }
static void mag_queue_snapshot() {}
static void mag_job_marker_snapshot() {}
struct Extension { void (*frame_poll)(void); };
static const Extension* mag_extension() { static const Extension e{nullptr}; return &e; }
enum { MAG_WALKER_IDLE, MAG_WALKER_OTHER, MAG_WALKER_FIFO, MAG_WALKER_PRESENT, MAG_WALKER_PUMP, MAG_SESSION_THREAD_WALKER };
static void mag_session_walker(int) {}
static void mag_session_register_thread(int) {}
static void mag_session_monitor_finish(const char*) {}
#define _Exit(code) throw Stop{}
