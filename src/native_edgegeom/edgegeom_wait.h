#pragma once
/* Host policy for an allocation still blocked after a label refresh. Only the
 * shim reads the clock and sleeps. Tests can advance time independently of the
 * host scheduler and the number of probes. */
#include <algorithm>
#include <atomic>
#include <cstdint>
#include <charconv>
#include <string_view>

namespace mag_edgegeom {

/* Only count intervals confirmed by the independently polling graphics loop.
 * A long graphics call while workers keep probing is a pause. If the worker
 * itself disappeared too, charge at most one second for the missing probes. */
struct RingStall {
    static constexpr uint64_t second = 1'000'000'000;
    uint64_t still_ns = 0, confirmed_ns = 0, probe_ns = 0, poll = 0;
    uint32_t label = 0, position = 0;
    bool paused = false;

    bool blocked(uint64_t now, uint64_t graphics_poll, bool loading, uint32_t address, uint32_t value) {
        const bool changed = label != address || position != value;
        if (changed) {
            label = address;
            position = value;
            still_ns = 0;
        }
        if (changed || loading || paused || poll != graphics_poll) {
            if (!changed && !loading && !paused) {
                const uint64_t elapsed = now - confirmed_ns;
                if (elapsed <= second) still_ns += elapsed;
                else if (now - probe_ns > second) still_ns += second;
            }
            confirmed_ns = now;
            poll = graphics_poll;
        }
        paused = loading;
        probe_ns = now;
        return still_ns >= 30 * second;
    }
};

enum class RingPolicy { watch, legacy, poll };

inline RingPolicy ring_policy(std::string_view value) {
    if (value == "legacy") return RingPolicy::legacy;
    if (value == "poll") return RingPolicy::poll;
    return RingPolicy::watch;
}

struct RingWait {
    RingStall stall;
    static constexpr uint64_t unlimited = UINT64_MAX;
    static constexpr uint64_t first_warning_ns = 2'000'000'000;
    static constexpr uint64_t repeat_ns = 10'000'000'000;
    uint64_t next_warning_ns = first_warning_ns;
    static constexpr uint64_t previous_ns = 50'000'000;
    uint64_t start_ns = 0;
    uint64_t probes = 0;
    uint64_t burst_ns = 0;
    unsigned burst = 0, pauses = 0;

    bool started() const { return pauses != 0; }

    /* A bare number is milliseconds. Reject partial parses and overflow. */
    static uint64_t budget(std::string_view value) {
        if (value == "0") return 0;
        uint64_t scale = 1'000'000;
        if (value.ends_with("ms")) value.remove_suffix(2);
        else if (value.ends_with("s")) { value.remove_suffix(1); scale *= 1000; }
        if (value.empty()) return unlimited;
        uint64_t n = 0;
        const char* end = value.data() + value.size();
        const auto parsed = std::from_chars(value.data(), end, n);
        return parsed.ec == std::errc{} && parsed.ptr == end && n && n <= unlimited / scale
            ? n * scale : unlimited;
    }

    bool warning_due(uint64_t now_ns) {
        const uint64_t elapsed = now_ns - start_ns;
        if (!started() || elapsed < next_warning_ns) return false;
        /* After suspension report once and resume the original cadence. */
        next_warning_ns += (1 + (elapsed - next_warning_ns) / repeat_ns) * repeat_ns;
        return true;
    }

    /* Zero means a legacy yield or an immediate poll. Keep the first four
     * backoffs separate from the count of actual reservation retries. */
    bool next_pause(uint64_t now_ns, uint64_t& pause_ns, uint64_t budget_ns = unlimited,
                    RingPolicy mode = RingPolicy::legacy) {
        if (!started()) start_ns = now_ns;
        const uint64_t elapsed = now_ns - start_ns;
        if (elapsed >= budget_ns) return false;
        if (pauses < 5) ++pauses;
        uint64_t interval = 0;
        if (mode == RingPolicy::watch) interval = 1'000'000;  // missed notification fallback
        if (mode == RingPolicy::legacy && pauses > 4)
            interval = elapsed < 1'000'000 ? 50'000 : elapsed < previous_ns ? 250'000 : 1'000'000;
        pause_ns = std::min(interval, budget_ns - elapsed);
        return true;
    }

    /* A line is shared. Bound repeated false wakes even if another label
     * is written continuously. After eight fast probes take one timed nap. */
    bool noisy(uint64_t now) {
        if (!burst || now - burst_ns >= 100'000) {
            burst = 0;
            burst_ns = now;
        }
        if (++burst <= 8) return false;
        burst = 0;
        return true;
    }
};

/* Only compare fresh samples taken during the wait, never the cached cursor.
 * A change back to the initial value must not erase an observed movement. */
struct LabelProgress {
    uint32_t address = 0, first = 0, latest_address = 0, latest = 0;
    bool repeated = false, moved = false, changed_label = false;

    void observe(uint32_t label, uint32_t value) {
        latest_address = label;
        latest = value;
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
    std::atomic<uint64_t> max_us{0}, total_ns{0}, probes{0};
    std::atomic<uint64_t> over_34ms{0};

    static bool long_wait(uint64_t ns) { return ns > 34'000'000; }
    void add(uint64_t ns, uint64_t retries) {
        total_ns.fetch_add(ns, std::memory_order_relaxed);
        probes.fetch_add(retries, std::memory_order_relaxed);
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
