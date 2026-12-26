#pragma once
/* Only retail 2.12 has this smoothing pass. Retail v1.0 uses a different method. */
#ifdef MAG_RETAIL_V212
#define MAG_EDGE_SMOOTHING_SUPPORTED 1
#else
#define MAG_EDGE_SMOOTHING_SUPPORTED 0
#endif

#ifdef __cplusplus
#include <stdint.h>
#include <stdio.h>
#include <string.h>

namespace mag {
inline bool edge_smoothing_disabled(const char *setting, bool launcher) {
    return MAG_EDGE_SMOOTHING_SUPPORTED && !launcher && setting && !strcmp(setting, "off");
}

#if MAG_EDGE_SMOOTHING_SUPPORTED
// Retail 2.12 checks this byte five times per picture, including before the job wait.
// Set it once before guest execution. A zero VM size means the full 32-bit space on Windows.
inline void disable_edge_smoothing(uint8_t *base, uint32_t vm_size) {
    constexpr uint32_t address = 0x01620300u;
    if (!base || (vm_size && address >= vm_size)) {
        fprintf(stderr, "[mag] Edge smoothing unchanged: address outside guest memory\n");
        return;
    }
    const unsigned current = base[address];
    if (current != 1) {
        fprintf(stderr, "[mag] Edge smoothing unchanged: expected 1, found %u\n", current);
        return;
    }
    base[address] = 0;
    fprintf(stderr, "[mag] Edge smoothing disabled\n");
}

// Keep even the guest range check off the default launch path.
inline void apply_edge_smoothing(const char *value, uint8_t *base, uint32_t vm_size) {
    if (!value || strcmp(value, "0")) return;
    disable_edge_smoothing(base, vm_size);
}
#else
inline void apply_edge_smoothing(const char *, uint8_t *, uint32_t) {}
#endif
}  // namespace mag
#endif
