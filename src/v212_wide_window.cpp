// Vulkan hands the exact game window to the native keyboard on its owner
// thread, even without the controls adapter. Keep the SDK's attach/detach
// semantics and never pass the handle to a guest thread.
#include "v212_wide_view.h"
#ifdef _WIN32
#include <windows.h>
#else
#include <SDL2/SDL.h>
#include <SDL2/SDL_vulkan.h>
#endif

static void* game_window;
extern "C" void mag_sdk_set_game_window(void*);

#ifdef _WIN32
extern "C" void osk_native_win32_set_window(void* window)
#else
extern "C" void osk_native_sdl_set_window(void* window)
#endif
{
    if (mag_wide_enabled()) game_window = window;
    mag_sdk_set_game_window(window);
}

void mag::poll_wide_window() {
    if (!mag_wide_enabled()) return;
    int w = 0, h = 0;
#ifdef _WIN32
    HWND window = static_cast<HWND>(game_window);
    RECT rect{};
    if (window && !IsIconic(window) && GetClientRect(window, &rect)) {
        w = rect.right - rect.left;
        h = rect.bottom - rect.top;
    }
#else
    auto* window = static_cast<SDL_Window*>(game_window);
    if (window && !(SDL_GetWindowFlags(window) & (SDL_WINDOW_HIDDEN | SDL_WINDOW_MINIMIZED)))
        SDL_Vulkan_GetDrawableSize(window, &w, &h);
#endif
    mag_wide_drawable(w, h);
}
