#pragma once
#include <stdint.h>

#ifdef __cplusplus
// Only the reviewed consumer entries construct this guard. A null entry
// callback leaves the bound camera and even its pointer unread.
struct MagWideScope {
    static uint32_t (*enter)(uint32_t& saved);
    uint32_t saved;
    const uint32_t address = enter ? enter(saved) : 0;
    MagWideScope() = default;
    MagWideScope(const MagWideScope&) = delete;
    ~MagWideScope() { if (address) restore(address, saved); }
private:
    static void restore(uint32_t address, uint32_t saved);
};

namespace mag {
bool enable_wide_view(const char* value);
void project_wide_view();
void poll_wide_window();
}

extern "C" {
#endif
// Window owner only. Supply the full drawable before fitting the picture.
// The result is the aspect already accepted by the camera.
int mag_wide_enabled(void);
double mag_wide_drawable(int width, int height);
#ifdef __cplusplus
}
#endif
