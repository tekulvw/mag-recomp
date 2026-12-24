/* LAB ONLY (branch lab/frame-end-free-proof, never merged): holds back the pickup of the job that
 * the frame-end free reuses too early (docs/frame-end-job-free.md), so that the race is lost on
 * purpose and the fix can be measured in the game.
 *
 * MAG_LAB_JOB_PICKUP_DELAY_MS=N (1 to 200): an SPU that enters the engine's main job list while
 * that job is submitted and not taken up stays out of the list for up to N ms, or until the job is
 * taken or its record is freed. Unset or 0: nothing is registered and the build behaves as without this file.
 *
 * It wraps the runtime's native WWS job manager: it registers the same implementation first,
 * under the same image identity, with this run function in front. Needs
 * PS3RECOMP_SPURS_NATIVE_PM=1, the default on Windows. */
#include "ppu_recomp.h"
#include "spurs_native_pm.h"

#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <thread>

namespace {

constexpr uint32_t job = 0x0176A430, list = 0x01768C00;  /* retail 2.12 */

int delay_ms;
std::atomic<uint64_t> held;

/* The same reads as src/mag_frame_end_free.cpp. */
bool waiting_for_pickup(uint32_t line) {
    const uint32_t record = vm_read32(job + 0x94);
    return record >= 0x10000 && record < 0x10000000 && vm_read32(record + 648) == job &&
           vm_read32(record + 676) == list && vm_read16(line + 0x72) < vm_read16(record + 672);
}

int delayed_run(spu_context *c, const spurs_native_pm_run *a) {
    const uint32_t line = uint32_t(a->wkl_data);
    if (line == vm_read32(list) && waiting_for_pickup(line)) {
        const uint64_t n = held.fetch_add(1, std::memory_order_relaxed) + 1;
        if (n == 1 || n % 10000 == 0) {
            std::fprintf(stderr, "[mag lab] SPU held out of the main job list for up to %d ms (time %llu, wid %u)\n",
                         delay_ms, (unsigned long long)n, a->wid);
            std::fflush(stderr);
        }
        const auto until = std::chrono::steady_clock::now() + std::chrono::milliseconds(delay_ms);
        while (waiting_for_pickup(line) && std::chrono::steady_clock::now() < until)
            std::this_thread::sleep_for(std::chrono::microseconds(200));
    }
    return spurs_wwsjm_native()->run(c, a);
}

/* The SHA-256 of the policy module image the implementation was written for, as the runtime's
 * runtime/spu/wwsjm/wwsjm_run.inc states it; its public descriptor leaves the field empty. */
constexpr uint8_t image_sha256[32] = {
    0x6a, 0x3a, 0xf9, 0x05, 0x18, 0xaf, 0x72, 0xed, 0x79, 0x0b, 0x36, 0xb2, 0x08, 0x1a, 0xb2, 0x04,
    0x02, 0x37, 0xd3, 0x78, 0xbf, 0x36, 0x44, 0xd4, 0x46, 0x13, 0x56, 0xb4, 0x4b, 0xcf, 0xc5, 0x8a};

const bool installed = [] {
    const char *value = std::getenv("MAG_LAB_JOB_PICKUP_DELAY_MS");
    delay_ms = value ? std::atoi(value) : 0;
    if (delay_ms <= 0) return false;
    if (delay_ms > 200) delay_ms = 200;
    static spurs_native_pm delayed = *spurs_wwsjm_native();
    for (int i = 0; i < 32; ++i) delayed.sha256[i] = image_sha256[i];
    delayed.run = delayed_run;
    const bool ok = spurs_native_pm_register(&delayed) == 0;
    std::fprintf(stderr, "[mag lab] MAG_LAB_JOB_PICKUP_DELAY_MS=%d: %s\n", delay_ms,
                 ok ? "installed" : "NOT installed, this run does not count");
    return ok;
}();

}  // namespace
