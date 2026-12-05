// The settings window's pump seams for a build without that window (retail 2.12 on Windows and
// Linux, cmake/MagControls.cmake). The desktop capture backends call them from the game window's
// pump (src/player_input_win32_window.c, src/player_input_sdl_keyboard.c). There is no display
// preview, saved output size or input hold here. F10 opens nothing, but on Windows it is still
// withheld from the window: its default handling enters the window's menu mode and stalls the pump.
#include "player_settings_session.h"

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

extern "C" void mag_player_settings_win32_window(void*) {}
extern "C" void mag_player_settings_win32_pump(void) {}
extern "C" int mag_player_settings_win32_message(const void* message) {
    const MSG* msg = static_cast<const MSG*>(message);
    if (!msg || msg->wParam != VK_F10) return 0;
    switch (msg->message) {
    case WM_KEYDOWN:
    case WM_SYSKEYDOWN:
    case WM_KEYUP:
    case WM_SYSKEYUP:
        return 1;
    default:
        return 0;
    }
}
#else
extern "C" void mag_player_settings_sdl_pump(void*) {}
#endif
