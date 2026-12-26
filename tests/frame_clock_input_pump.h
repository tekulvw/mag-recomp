// Virtual host for the frame clock's loop: tests/test_frame_clock_input_pump.py compiles this
// ahead of the actual frame_clock() text of src/main.cpp and FRAME_CLOCK_MAIN after it. Time is
// simulated, so a minute of play takes milliseconds and every run is identical. It models a FIFO
// (vsync) swapchain whose present blocks while its images are all queued, a guest that renders and
// flips, and a player who taps a key and moves the mouse all the time. The window pump is the only
// place the key and the mouse are read. Mouse motion then takes the game's own path: the capture
// core and the controls engine, read by a guest thread that samples at its own rate.
#pragma once
#include "frame_present_policy.h"
#include "frame_pump_policy.h"
#include "player_desktop_capture_core.h"
#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>

using DWORD = unsigned long;
using LPVOID = void*;
using ULONGLONG = unsigned long long;
#define WINAPI
#define WINDOW_WIDTH 64
#define WINDOW_HEIGHT 64
#define RSX_BACKEND_NAME "virtual"
#define MAG_WINDOW_TITLE "virtual"
#define MAG_PLAYER_SETTINGS 1

constexpr double kMouseStartMs = 1000, kMouseReportMs = 1;   // a 1000 Hz mouse

struct Scenario {
    const char* name = "";
    double refresh_hz = 60;     // 0: present never blocks (mailbox, or a present thread that drops)
    double render_ms = 5;       // guest time per frame
    double walk_ms = 0.5;       // host time to walk one frame's commands
    bool waits_for_flip = true; // a title that starts a frame when its last flip completed
    double stall_at_ms = 0, stall_ms = 0;  // one long host stall inside the FIFO walk
    double seconds = 120;
    double close_at_ms = 0;     // the player closes the window
    double read_hz = 57;        // how often the guest samples its input, on its own thread
};

struct World {
    Scenario s;
    double t = 0;               // ms
    // Swapchain: three images, so two may wait behind the one on screen.
    std::deque<double> shown_at;
    // Guest.
    double ready_at = 0;
    bool rendering = true, executed_waiting = false;
    unsigned executed = 0, taken = 0;
    // Results.
    unsigned long pumps = 0, ticks = 0, presents = 0, settings_polls = 0, frame_polls = 0;
    unsigned burst = 0, max_burst = 0;
    unsigned frames_since_pump = 0, max_frames_since_pump = 0;
    double last_pump = 0, max_pump_gap = 0;
    unsigned last_shown = 0;
    unsigned long new_frames = 0;           // presents of a flip not presented before
    long moved_x = 0, moved_y = 0;          // what the mouse did
    double read_x = 0, read_y = 0;          // what the guest was given
    unsigned long reads = 0, moving_reads = 0;
    double next_read = 0, next_motion = kMouseStartMs, max_motion_delay = 0, motion_delay = 0;
    unsigned long motions = 0;
    long owed = 0;                          // ticks the clock is behind at the end
    uint32_t noise = 1;
    std::deque<double> unread;              // when each motion report the engine holds was made
    bool in_backend = false, reentered = false, closed = false;
    int taps = 0, seen = 0, last_seen = -1;
} w;
struct Stop {};

// The host window: always focused, so motion may be lost only by the loop or the path under test.
struct Window final : mag::DesktopCapturePlatform {
    uint64_t clock = 0;
    bool window_attached() override { return true; }
    bool window_focused() override { return true; }
    bool input_blocked() override { return false; }
    bool raw_mouse_available() override { return true; }
    bool set_relative(bool) override { return true; }
    mag::DesktopPressedState pressed() override { return {}; }
    uint64_t now_ns() override { return ++clock; }
};
struct Mouse {
    Window window;
    mag::DesktopCaptureEngineSink sink;
    mag::DesktopCaptureCore core{window, sink};
    uint64_t sample = 0;
    Mouse()
    {
        mag::mag_controls_configure({});
        mag::mag_controls_set_supported_context(true);
        core.request_enabled(true);
        core.request_mouse(true);
        core.refresh();
    }
} * mouse;

// The guest thread samples its input, as the controls adapter does: seal, attach, retire. Reading
// the same sample again must not give the motion again.
static void guest_read(double at)
{
    const mag::InputFrameKey key{1, ++mouse->sample, 0};
    mag::mag_controls_seal_sample(key);
    const auto frame = mag::mag_controls_attach_sample(key, mag::InputContext::OnFoot);
    const auto again = mag::mag_controls_attach_sample(key, mag::InputContext::OnFoot);
    if (again.mouse_dx != frame.mouse_dx || again.mouse_dy != frame.mouse_dy) w.read_x += 1e9;
    mag::mag_controls_retire_frame(key);
    w.read_x += frame.mouse_dx;
    w.read_y += frame.mouse_dy;
    ++w.reads;
    if (frame.mouse_dx || frame.mouse_dy) ++w.moving_reads;
    for (const double made : w.unread) {
        w.motion_delay += at - made;
        w.max_motion_delay = std::max(w.max_motion_delay, at - made);
    }
    w.unread.clear();
}
static void spend(double ms)
{
    w.t += ms;
    for (; w.next_read <= w.t; w.next_read += 1000 / w.s.read_hz) guest_read(w.next_read);
    if (w.t > w.s.seconds * 1000) throw Stop{};
}
// Everything the mouse reported since the last pump, one report at a time: the guest thread may
// sample between any two of them.
static void deliver_motion(bool interleave)
{
    const auto stamp = mouse->core.stamp();
    for (const double until = w.t; w.next_motion <= until; w.next_motion += kMouseReportMs) {
        w.noise = w.noise * 1664525u + 1013904223u;
        const int dx = (int)(w.noise >> 16) % 15 - 5, dy = (int)(w.noise >> 24) % 15 - 8;
        w.moved_x += dx;
        w.moved_y += dy;
        ++w.motions;
        w.unread.push_back(w.next_motion);
        mouse->core.mouse_motion(dx, dy, stamp);
        if (interleave) spend(0.0005);
    }
    mouse->core.refresh();
}
static void enter() { if (w.in_backend) w.reentered = true; w.in_backend = true; }
static void leave() { w.in_backend = false; }

static void display_present(unsigned flip)
{
    if (flip != w.last_shown) { w.last_shown = flip; ++w.new_frames; }
    enter();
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
    ++w.presents;
    w.max_frames_since_pump = std::max(w.max_frames_since_pump, ++w.frames_since_pump);
    leave();
}

static uint64_t mag_frame_clock_ms() { return (uint64_t)w.t; }
static void cellGcmTickVBlank() { ++w.ticks; w.max_burst = std::max(w.max_burst, ++w.burst); spend(0.001); }
static void cellGcmTickFlip()
{
    if (w.s.waits_for_flip && w.executed_waiting) {   // the flip completes; the title starts its next frame
        w.executed_waiting = false;
        w.rendering = true;
        w.ready_at = w.t + w.s.render_ms;
    }
}
static void cellGcm_rsx_process_fifo()
{
    enter();
    spend(0.005);
    if (w.s.stall_ms && w.t >= w.s.stall_at_ms) {
        const double ms = w.s.stall_ms;
        w.s.stall_ms = 0;
        spend(ms);
    }
    if (w.rendering && w.t >= w.ready_at) {
        spend(w.s.walk_ms);
        ++w.executed;
        if (w.s.waits_for_flip) { w.rendering = false; w.executed_waiting = true; }
        else w.ready_at = std::max(w.ready_at + w.s.render_ms, w.t - w.s.render_ms);
    }
    leave();
}
static void idle_wait(unsigned ms)
{
    w.burst = 0;
    double until = w.t + ms;
    if (w.rendering && w.ready_at > w.t) until = std::min(until, w.ready_at);   // the put kick
    spend(std::max(until - w.t, 0.01));
}
static int window_pump()
{
    enter();
    spend(0.02);
    ++w.pumps;
    w.max_pump_gap = std::max(w.max_pump_gap, w.t - w.last_pump);
    w.last_pump = w.t;
    w.frames_since_pump = 0;
    deliver_motion(true);
    // One 150 ms tap a second.
    const int tap = (int)(w.t / 1000) - 1;
    const double into = w.t - (tap + 1) * 1000.0;
    if (tap >= 0 && into < 150 && tap != w.last_seen) { w.last_seen = tap; ++w.seen; }
    leave();
    if (w.s.close_at_ms && w.t >= w.s.close_at_ms) { w.closed = true; return -1; }
    return 0;
}

/* ---- the names frame_clock() uses ---- */
struct CellGcmFlipReceipt { unsigned flip_count; };
static int cellGcm_take_flip_receipt(CellGcmFlipReceipt* r)
{
    if (w.taken == w.executed) return 0;
    r->flip_count = w.taken = w.executed;
    return 1;
}
static void cellGcm_latest_flip_receipt(CellGcmFlipReceipt* r) { r->flip_count = w.executed; }
static void present_guest_frame(const CellGcmFlipReceipt& r) { display_present(r.flip_count); }
struct MagRsxConsumerLease { ~MagRsxConsumerLease() {} };
static bool g_native_consumer = true;
static void cellGcm_fifo_kick_wait(unsigned ms) { idle_wait(ms); }
static void Sleep(unsigned ms) { idle_wait(ms); }
static int rsx_backend_init(int, int, const char*) { return 0; }
static void rsx_backend_present() { display_present(0); }
static int rsx_backend_pump() { return window_pump(); }
static void mag_player_settings_attach() {}
static void mag_player_settings_poll() { ++w.settings_polls; }
static void mag_queue_snapshot() {}
static void mag_job_marker_snapshot() {}
static void frame_poll() { ++w.frame_polls; }
struct Extension { void (*frame_poll)(void); };
static const Extension* mag_extension() { static const Extension e{frame_poll}; return &e; }
enum { MAG_WALKER_IDLE, MAG_WALKER_OTHER, MAG_WALKER_FIFO, MAG_WALKER_PRESENT, MAG_WALKER_PUMP, MAG_SESSION_THREAD_WALKER };
static void mag_session_walker(int) {}
static void mag_session_register_thread(int) {}
static void mag_session_monitor_finish(const char*) {}
namespace mag { static void let_supervisor_come_to_front() {} }
#define _Exit(code) throw Stop{}
