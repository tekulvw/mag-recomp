// The display's refresh rate for the session summary (src/mag_session_monitor.h,
// mag_display_refresh_hz). Read once, after the game's window opens. Engine only: it links the
// platform's display API (user32 on Windows, CoreGraphics on macOS).
#include "mag_session_monitor.h"

#if defined(_WIN32)
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#elif defined(__APPLE__)
#include <CoreGraphics/CoreGraphics.h>
#endif

extern "C" double mag_display_refresh_hz(void) {
#if defined(_WIN32)
    // The primary display's current mode. 0 and 1 mean the hardware's default rate: unknown.
    DEVMODEW mode{};
    mode.dmSize = sizeof mode;
    if (EnumDisplaySettingsW(nullptr, ENUM_CURRENT_SETTINGS, &mode) && mode.dmDisplayFrequency > 1)
        return double(mode.dmDisplayFrequency);
    return 0;
#elif defined(__APPLE__)
    // The main display's mode. Built-in panels with a variable rate report 0: unknown.
    double hz = 0;
    if (CGDisplayModeRef mode = CGDisplayCopyDisplayMode(CGMainDisplayID())) {
        hz = CGDisplayModeGetRefreshRate(mode);
        CGDisplayModeRelease(mode);
    }
    return hz > 0 ? hz : 0;
#else
    // Linux: no display API is linked outside SDL's window; unknown.
    return 0;
#endif
}
