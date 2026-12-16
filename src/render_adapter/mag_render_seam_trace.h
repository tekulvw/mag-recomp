/* Default-off MAG_RENDER_ADAPTER_SEAM_TRACE=1: bounded stderr records of the observer seams'
 * registers, for qualifying a retail target's seam table in a lab run
 * (docs/render-frontend/retail-v2.12.md, "Seam trace"). The records read registers and guest
 * memory only and change nothing.
 *
 * MAG_RENDER_ADAPTER_SEAM_TRACE_ARM=<path> (optional): records count and print only while that
 * file exists, so a run can start recording once the game is in-world. Records seen while it is
 * absent do not count toward the caps. Unset: every record counts, as before. */
#pragma once
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>

inline bool mag_render_seam_trace_enabled() noexcept {
    static const bool enabled = [] {
        const char* value = std::getenv("MAG_RENDER_ADAPTER_SEAM_TRACE");
        return value && value[0] == '1' && !value[1];
    }();
    return enabled;
}

/* True while a record may count and print: the trace is on and, when an arm file is named, it
 * exists. The file is looked for at most every 250 ms; between looks the last answer holds. */
inline bool mag_render_seam_trace_active() noexcept {
    if (!mag_render_seam_trace_enabled()) return false;
    static const char* const arm = [] {
        const char* value = std::getenv("MAG_RENDER_ADAPTER_SEAM_TRACE_ARM");
        return value && *value ? value : static_cast<const char*>(nullptr);
    }();
    if (!arm) return true;
    static std::atomic<int64_t> looked{};  // steady-clock milliseconds + 1 of the last look; 0: never
    static std::atomic<bool> present{};
    const int64_t now = std::chrono::duration_cast<std::chrono::milliseconds>(
                            std::chrono::steady_clock::now().time_since_epoch()).count() + 1;
    int64_t last = looked.load(std::memory_order_relaxed);
    if ((!last || now - last >= 250) && looked.compare_exchange_strong(last, now, std::memory_order_relaxed)) {
        std::FILE* file = std::fopen(arm, "rb");
        if (file) std::fclose(file);
        present.store(file != nullptr, std::memory_order_relaxed);
    }
    return present.load(std::memory_order_relaxed);
}
