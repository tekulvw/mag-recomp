/* LAB ONLY (branch lab/frame-end-free-proof, never merged): holds back the pickup of the job that
 * the frame-end free reuses too early (docs/frame-end-job-free.md), so that the race is lost on
 * purpose and the fix can be measured in the game.
 *
 * MAG_LAB_JOB_PICKUP_DELAY_MS=N (1 to 200) or MAG_LAB_JOB_PICKUP_DELAY_US=N (1 to 200000), whole
 * numbers, never both: an SPU that enters the engine's main job list while that job is submitted and
 * not taken up stays out of the list for up to that long, or until the job is taken or its record is
 * freed. Unset or 0: nothing is registered and the build behaves as without this file. Any other
 * value ends the process with exit code 2, so that a mistyped delay cannot pass for a run without one.
 *
 * Delays below 5 ms are spun, because a sleep can take milliseconds longer than asked. Longer ones
 * sleep in short steps and can overshoot. The log gives the longest hold really measured.
 *
 * It wraps the runtime's native WWS job manager: it registers the same implementation first,
 * under the same image identity, with this run function in front. Needs
 * PS3RECOMP_SPURS_NATIVE_PM=1, the default on Windows. */
#include "ppu_recomp.h"
#include "spurs_native_pm.h"

#include <atomic>
#include <cerrno>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <thread>
#if defined(_M_X64) || defined(__x86_64__)
#include <immintrin.h>
#endif

namespace {

constexpr uint32_t job = 0x0176A430, list = 0x01768C00;  /* retail 2.12 */

constexpr long max_us = 200000, spin_below_us = 5000;

long delay_us;
std::atomic<uint64_t> holds, full_holds, longest_us, logged_us, logged_at_ms;

/* The same reads as src/mag_frame_end_free.cpp. */
bool waiting_for_pickup(uint32_t line) {
    const uint32_t record = vm_read32(job + 0x94);
    return record >= 0x10000 && record < 0x10000000 && vm_read32(record + 648) == job &&
           vm_read32(record + 676) == list && vm_read16(line + 0x72) < vm_read16(record + 672);
}

void spin_pause() {
#if defined(_M_X64) || defined(__x86_64__)
    _mm_pause();
#endif
}

/* Logs the first hold, each clearly longer one, and otherwise at most one line in 5 seconds. */
void log_holds(uint64_t now_ms) {
    const uint64_t longest = longest_us.load(), before = logged_us.load();
    uint64_t last = logged_at_ms.load();
    if (last && longest <= before + before / 4 + 50 && now_ms - last < 5000) return;
    if (!logged_at_ms.compare_exchange_strong(last, now_ms)) return;  /* another SPU logs it */
    logged_us = longest;
    std::fprintf(stderr, "[mag lab] SPU held out of the main job list: %llu times, %llu for the full %ld us, longest %llu us\n",
                 (unsigned long long)holds.load(), (unsigned long long)full_holds.load(), delay_us,
                 (unsigned long long)longest);
    std::fflush(stderr);
}

int delayed_run(spu_context *c, const spurs_native_pm_run *a) {
    using namespace std::chrono;
    const uint32_t line = uint32_t(a->wkl_data);
    if (line != vm_read32(list) || !waiting_for_pickup(line)) return spurs_wwsjm_native()->run(c, a);

    const auto start = steady_clock::now(), until = start + microseconds(delay_us);
    auto now = start;
    bool waiting = true;
    while (waiting && now < until) {
        if (delay_us < spin_below_us) spin_pause();
        else std::this_thread::sleep_for(microseconds(200));
        waiting = waiting_for_pickup(line);
        now = steady_clock::now();
    }
    const uint64_t held = uint64_t(duration_cast<microseconds>(now - start).count());
    ++holds;
    if (waiting) ++full_holds;
    uint64_t longest = longest_us.load();
    while (held > longest && !longest_us.compare_exchange_weak(longest, held)) {}
    const int result = spurs_wwsjm_native()->run(c, a);
    /* After the run, so that writing the line does not lengthen the hold. */
    log_holds(uint64_t(duration_cast<milliseconds>(steady_clock::now().time_since_epoch()).count()) + 1);
    return result;
}

/* The SHA-256 of the policy module image the implementation was written for, as the runtime's
 * runtime/spu/wwsjm/wwsjm_run.inc states it; its public descriptor leaves the field empty. */
constexpr uint8_t image_sha256[32] = {
    0x6a, 0x3a, 0xf9, 0x05, 0x18, 0xaf, 0x72, 0xed, 0x79, 0x0b, 0x36, 0xb2, 0x08, 0x1a, 0xb2, 0x04,
    0x02, 0x37, 0xd3, 0x78, 0xbf, 0x36, 0x44, 0xd4, 0x46, 0x13, 0x56, 0xb4, 0x4b, 0xcf, 0xc5, 0x8a};

[[noreturn]] void refuse(const char *name, const char *value, const char *why) {
    std::fprintf(stderr, "[mag lab] %s=%s refused: %s. Stopping, no run was made.\n", name, value, why);
    std::fflush(stderr);
    std::_Exit(2);
}

/* A whole number from 0 to max; anything else ends the process. */
long read_delay(const char *name, const char *value, long max) {
    char *end = nullptr;
    errno = 0;
    const long n = std::strtol(value, &end, 10);
    if (value[0] < '0' || value[0] > '9' || *end || errno || n > max)
        refuse(name, value, max == max_us ? "it takes a whole number of microseconds, 0 to 200000"
                                          : "it takes a whole number of milliseconds, 0 to 200; use MAG_LAB_JOB_PICKUP_DELAY_US for less than 1 ms");
    return n;
}

const bool installed = [] {
    constexpr const char *ms_name = "MAG_LAB_JOB_PICKUP_DELAY_MS", *us_name = "MAG_LAB_JOB_PICKUP_DELAY_US";
    const char *ms = std::getenv(ms_name), *us = std::getenv(us_name);
    if (!ms && !us) return false;
    if (ms && us) refuse(us_name, us, "MAG_LAB_JOB_PICKUP_DELAY_MS is set too, and only one of them can be");
    const char *name = us ? us_name : ms_name, *value = us ? us : ms;
    delay_us = us ? read_delay(name, value, max_us) : read_delay(name, value, max_us / 1000) * 1000;
    if (!delay_us) {
        std::fprintf(stderr, "[mag lab] %s=%s: off, no delay in effect\n", name, value);
        return false;
    }
    static spurs_native_pm delayed = *spurs_wwsjm_native();
    for (int i = 0; i < 32; ++i) delayed.sha256[i] = image_sha256[i];
    delayed.run = delayed_run;
    if (spurs_native_pm_register(&delayed) != 0) refuse(name, value, "the job manager could not be registered");
    std::fprintf(stderr, "[mag lab] %s=%s: installed, delay in effect %ld us (%s)\n", name, value, delay_us,
                 delay_us < spin_below_us ? "timed spin" : "sleeping");
    std::fflush(stderr);
    return true;
}();

}  // namespace
