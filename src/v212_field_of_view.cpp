#include "v212_field_of_view.h"
#include "ppu_recomp.h"
#include <cstdio>
#ifdef MAG_V212_WIDE_VIEW
#include "v212_wide_view.h"
#endif

extern "C" {
extern uint8_t* vm_base;
extern uint32_t ppu_vm_size;
}

// The lift consults this pointer only at the reviewed direct call. Nothing is
// installed at the default. Both the pointer and the choice are immutable once
// guest execution starts.
void (*mag_v212_fov_hook)(double&) = nullptr;

namespace {
#ifdef MAG_V212_FOV_SITE
constexpr uint32_t renderer_state = 0x01785470;
int vertical_degrees = MAG_FOV_DEFAULT;

void adjust_view(double& angle) {
    if (vm_read32(renderer_state) != 2) return;
    angle = mag::map_vertical_fov(angle, vertical_degrees);
#ifdef MAG_V212_WIDE_VIEW
    if (mag_wide_enabled()) mag::project_wide_view();
#endif
}
#endif
}

void mag::install_v212_fov(const char* value) {
    if (!value || !*value) return;
    const int degrees = parse_fov(value);
    if (degrees == MAG_FOV_DEFAULT) return;
#ifdef MAG_V212_FOV_SITE
    // A zero VM size denotes the full 32-bit address space.
    if (degrees && vm_base && (!ppu_vm_size || ppu_vm_size >= renderer_state + 4)) {
        vertical_degrees = degrees;
        mag_v212_fov_hook = adjust_view;
        std::fprintf(stderr, "[mag] Vertical field of view: %d\n", degrees);
        return;
    }
#endif
    std::fprintf(stderr, "[mag] Vertical field of view: unavailable\n");
}

#ifdef MAG_V212_WIDE_VIEW
void mag::install_v212_wide(const char* value) {
    if (enable_wide_view(value)) mag_v212_fov_hook = adjust_view;
}
#endif
