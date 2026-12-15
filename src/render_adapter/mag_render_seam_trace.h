/* Default-off MAG_RENDER_ADAPTER_SEAM_TRACE=1: bounded stderr records of the observer seams'
 * registers, for qualifying a retail target's seam table in a lab run
 * (docs/render-frontend/retail-v2.12.md, "Seam trace"). The records read registers and guest
 * memory only and change nothing. */
#pragma once
#include <cstdlib>

inline bool mag_render_seam_trace_enabled() noexcept {
    static const bool enabled = [] {
        const char* value = std::getenv("MAG_RENDER_ADAPTER_SEAM_TRACE");
        return value && value[0] == '1' && !value[1];
    }();
    return enabled;
}
