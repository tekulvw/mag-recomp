#pragma once
/* Host policy for an allocation still blocked after a label refresh. Only the
 * shim reads the clock and sleeps. Tests can advance time independently of the
 * host scheduler and the number of probes. */
#include <algorithm>
#include <atomic>
#include <cstdint>

namespace mag_edgegeom {

struct RingWait {
    static constexpr uint64_t default_ns = 2'000'000'000;
    static constexpr uint64_t previous_ns = 50'000'000;
    uint64_t start_ns = 0;
    unsigned yields = 0;

    bool started() const { return yields != 0; }

    /* Zero requests a yield. Once the deadline passes, do not back off again. */
    bool next_pause(uint64_t now_ns, uint64_t& pause_ns, uint64_t budget_ns = default_ns) {
        if (!started()) start_ns = now_ns;
        const uint64_t elapsed = now_ns - start_ns;
        if (elapsed >= budget_ns) return false;
        if (yields < 4) {
            ++yields;
            pause_ns = 0;
        } else {
            /* Probe promptly for brief stalls, then limit repeated label DMAs. */
            const uint64_t interval = elapsed < 1'000'000 ? 50'000 :
                                      elapsed < previous_ns ? 250'000 : 1'000'000;
            pause_ns = std::min(interval, budget_ns - elapsed);
        }
        return true;
    }
};

/* Only compare fresh samples taken during the wait, never the cached cursor.
 * A change back to the initial value must not erase an observed movement. */
struct LabelProgress {
    uint32_t address = 0, first = 0;
    bool repeated = false, moved = false, changed_label = false;

    void observe(uint32_t label, uint32_t value) {
        if (!address) { address = label; first = value; }
        else if (label != address) changed_label = true;
        else { repeated = true; moved |= value != first; }
    }
    const char* result() const {
        return !repeated || changed_label ? "unknown" : moved ? "yes" : "no";
    }
};

struct RingWaitTimes {
    static constexpr uint64_t edges_us[] = {100, 1000, 4000, 8000, 16000, 34000, 50000};
    static constexpr unsigned bin_count = sizeof(edges_us) / sizeof(edges_us[0]) + 1;
    std::atomic<uint64_t> bins[bin_count]{};
    std::atomic<uint64_t> max_us{0};
    std::atomic<uint64_t> over_34ms{0};

    static bool long_wait(uint64_t ns) { return ns > 34'000'000; }
    void add(uint64_t ns) {
        if (long_wait(ns)) over_34ms.fetch_add(1, std::memory_order_relaxed);
        const uint64_t us = ns / 1000;
        unsigned bin = 0;
        while (bin + 1 < bin_count && us >= edges_us[bin]) ++bin;
        uint64_t peak = max_us.load(std::memory_order_relaxed);
        while (peak < us && !max_us.compare_exchange_weak(peak, us, std::memory_order_relaxed)) {}
        bins[bin].fetch_add(1, std::memory_order_relaxed);
    }
};

}  // namespace mag_edgegeom
