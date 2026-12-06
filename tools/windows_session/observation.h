#pragma once
#include "owned_session.h"
#include "gpu_observation.h"
#include "display_awake.h"
namespace v212_session {
inline constexpr DWORD max_key_hold_ms = 5000;
struct InputResult { UINT down_queued = 0, up_queued = 0; bool paused = false; };
inline HWND owned_window(const Session& session, const Process& process) {
    if (!process.alive() || !session.owns(process.handle)) return nullptr;
    HWND active = GetForegroundWindow();
    DWORD active_pid = 0;
    if (active) GetWindowThreadProcessId(active, &active_pid);
    // Native text/settings dialogs belong to the same retained engine process.
    if (active_pid == process.pid && IsWindowVisible(active) && IsWindowEnabled(active)) return active;
    struct Search { DWORD pid; HWND window = nullptr; bool multiple = false; } search{process.pid};
    EnumWindows([](HWND window, LPARAM pointer) -> BOOL {
        auto& value = *reinterpret_cast<Search*>(pointer);
        DWORD pid = 0; GetWindowThreadProcessId(window, &pid);
        if (pid == value.pid && IsWindowVisible(window) && !GetWindow(window, GW_OWNER)) {
            if (value.window) value.multiple = true;
            value.window = window;
        }
        return TRUE;
    }, reinterpret_cast<LPARAM>(&search));
    if (search.multiple || !search.window) return nullptr;
    HWND popup = GetLastActivePopup(search.window);
    if (popup && popup != search.window && IsWindowVisible(popup)) {
        DWORD pid = 0; GetWindowThreadProcessId(popup, &pid);
        return pid == process.pid && IsWindowEnabled(popup) ? popup : nullptr;
    }
    return IsWindowEnabled(search.window) ? search.window : nullptr;
}
inline bool foreground(const Session& session, const Process& process, HWND window) {
    return window && owned_window(session, process) == window &&
        !IsIconic(window) && GetForegroundWindow() == window;
}
inline bool focus(const Session& session, const Process& process) {
    HWND window = owned_window(session, process);
    if (!window) return false;
    ShowWindowAsync(window, SW_RESTORE);
    SetForegroundWindow(window);
    return foreground(session, process, window);
}
inline InputResult press(const Session& session, const Process& process, WORD key, DWORD milliseconds) {
    InputResult result;
    HWND window = owned_window(session, process);
    const bool ordinary = (key >= 'A' && key <= 'Z') || (key >= '0' && key <= '9') ||
        key == VK_RETURN || key == VK_ESCAPE || key == VK_SPACE || key == VK_TAB ||
        key == VK_BACK || (key >= VK_LEFT && key <= VK_DOWN);
    bool held = false;
    for (int check : {static_cast<int>(key), VK_SHIFT, VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN})
        held = held || (GetAsyncKeyState(check) & 0x8000) != 0;
    if (!ordinary || milliseconds > max_key_hold_ms || !milliseconds || held || !foreground(session, process, window)) {
        result.paused = true; return result;
    }
    const UINT scan = MapVirtualKeyW(key, MAPVK_VK_TO_VSC_EX);
    if (!(scan & 0xff)) { result.paused = true; return result; }
    INPUT input{}; input.type = INPUT_KEYBOARD;
    input.ki.wScan = static_cast<WORD>(scan & 0xff);
    input.ki.dwFlags = KEYEVENTF_SCANCODE | ((scan & 0xff00) == 0xe000 ? KEYEVENTF_EXTENDEDKEY : 0);
    result.down_queued = SendInput(1, &input, sizeof input);
    if (!result.down_queued) { result.paused = true; return result; }
    const ULONGLONG until = GetTickCount64() + milliseconds;
    do {
        if (!foreground(session, process, window)) { result.paused = true; break; }
        Sleep(5);
    } while (GetTickCount64() < until);
    // Release only the key inserted above, even when foreground ownership changes.
    input.ki.dwFlags |= KEYEVENTF_KEYUP;
    result.up_queued = SendInput(1, &input, sizeof input);
    if (!result.up_queued) result.paused = true;
    return result;
}
// Hold the first ordinary key, then add the second, within one bounded operation.
inline InputResult overlap(const Session& session, const Process& process, WORD first, WORD second,
                           DWORD lead_ms, DWORD overlap_ms) {
    InputResult result;
    HWND window = owned_window(session, process);
    auto ordinary = [](WORD key) {
        return (key >= 'A' && key <= 'Z') || (key >= '0' && key <= '9') ||
            key == VK_RETURN || key == VK_ESCAPE || key == VK_SPACE || key == VK_TAB ||
            key == VK_BACK || (key >= VK_LEFT && key <= VK_DOWN);
    };
    if (first == second || !ordinary(first) || !ordinary(second) || !lead_ms || !overlap_ms ||
        lead_ms > max_key_hold_ms || overlap_ms > max_key_hold_ms - lead_ms ||
        !foreground(session, process, window)) { result.paused = true; return result; }
    for (int key : {static_cast<int>(first), static_cast<int>(second), VK_SHIFT, VK_CONTROL, VK_MENU, VK_LWIN, VK_RWIN})
        if (GetAsyncKeyState(key) & 0x8000) { result.paused = true; return result; }
    INPUT keys[2]{};
    const WORD values[2]{first, second};
    for (unsigned index = 0; index < 2; ++index) {
        const UINT scan = MapVirtualKeyW(values[index], MAPVK_VK_TO_VSC_EX);
        if (!(scan & 0xff)) { result.paused = true; return result; }
        keys[index].type = INPUT_KEYBOARD;
        keys[index].ki.wScan = static_cast<WORD>(scan & 0xff);
        keys[index].ki.dwFlags = KEYEVENTF_SCANCODE | ((scan & 0xff00) == 0xe000 ? KEYEVENTF_EXTENDEDKEY : 0);
    }
    auto wait = [&](DWORD milliseconds) {
        const ULONGLONG until = GetTickCount64() + milliseconds;
        do {
            if (!foreground(session, process, window)) { result.paused = true; return false; }
            Sleep(5);
        } while (GetTickCount64() < until);
        return true;
    };
    result.down_queued = SendInput(1, &keys[0], sizeof(INPUT));
    if (!result.down_queued) { result.paused = true; return result; }
    if (wait(lead_ms)) {
        // Do not take over a second key that became held during the lead interval.
        if (GetAsyncKeyState(second) & 0x8000) result.paused = true;
        else {
            const UINT sent = SendInput(1, &keys[1], sizeof(INPUT));
            result.down_queued += sent;
            if (sent) wait(overlap_ms);
            else result.paused = true;
        }
    }
    // Release every inserted key, including after focus loss or partial insertion.
    for (UINT index = result.down_queued; index > 0; --index) {
        keys[index - 1].ki.dwFlags |= KEYEVENTF_KEYUP;
        result.up_queued += SendInput(1, &keys[index - 1], sizeof(INPUT));
    }
    if (result.up_queued != result.down_queued) result.paused = true;
    return result;
}
inline bool capture(const Session& session, const Process& process, const std::filesystem::path& path, bool gpu = false) {
    struct PixelCoordinates {
        DPI_AWARENESS_CONTEXT previous = SetThreadDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        ~PixelCoordinates() { if (previous) SetThreadDpiAwarenessContext(previous); }
    } coordinates;
    if (!coordinates.previous) return false;
    HWND window = owned_window(session, process);
    RECT area{};
    if (!foreground(session, process, window) || !GetClientRect(window, &area) ||
        area.right <= 0 || area.bottom <= 0 || area.right > 16384 || area.bottom > 16384) return false;
    POINT origin{};
    if (!ClientToScreen(window, &origin)) return false;
    RECT screen{origin.x, origin.y, origin.x + area.right, origin.y + area.bottom};
    auto unobscured = [&] {
        if (gpu && !current_input_desktop()) return false;
        if (!foreground(session, process, window)) return false;
        const LONG left = GetSystemMetrics(SM_XVIRTUALSCREEN), top = GetSystemMetrics(SM_YVIRTUALSCREEN);
        if (screen.left < left || screen.top < top || screen.right > left + GetSystemMetrics(SM_CXVIRTUALSCREEN) ||
            screen.bottom > top + GetSystemMetrics(SM_CYVIRTUALSCREEN)) return false;
        unsigned examined = 0;
        for (HWND above = GetWindow(window, GW_HWNDPREV); above; above = GetWindow(above, GW_HWNDPREV)) {
            if (++examined > 1024) return false;
            RECT other{}, intersection{};
            if (IsWindowVisible(above) && !IsIconic(above) && GetWindowRect(above, &other) &&
                IntersectRect(&intersection, &screen, &other)) return false;
        }
        return true;
    };
    if (!unobscured()) return false;
    BITMAPINFO info{};
    info.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
    info.bmiHeader.biWidth = area.right; info.bmiHeader.biHeight = -area.bottom;
    info.bmiHeader.biPlanes = 1; info.bmiHeader.biBitCount = 32; info.bmiHeader.biCompression = BI_RGB;
    HDC dc = CreateCompatibleDC(nullptr);
    if (!dc) return false;
    void* pixels = nullptr;
    HBITMAP bitmap = CreateDIBSection(dc, &info, DIB_RGB_COLORS, &pixels, nullptr, 0);
    if (!bitmap) { DeleteDC(dc); return false; }
    HGDIOBJ previous = SelectObject(dc, bitmap);
    HDC display = gpu ? nullptr : GetDC(nullptr);
    bool ok = gpu ? gpu_client_pixels(screen, pixels) :
        display && BitBlt(dc, 0, 0, area.right, area.bottom, display, origin.x, origin.y, SRCCOPY);
    if (display) ReleaseDC(nullptr, display);
    GdiFlush();
    ok = ok && unobscured();
    if (ok) {
        const DWORD bytes = static_cast<DWORD>(area.right) * static_cast<DWORD>(area.bottom) * 4;
        BITMAPFILEHEADER header{}; header.bfType = 0x4d42;
        header.bfOffBits = sizeof header + sizeof(BITMAPINFOHEADER); header.bfSize = header.bfOffBits + bytes;
        HANDLE file = CreateFileW(path.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
        if (file == INVALID_HANDLE_VALUE) ok = false;
        else {
            auto write = [&](const void* data, DWORD count) {
                DWORD written = 0; return WriteFile(file, data, count, &written, nullptr) && written == count;
            };
            ok = write(&header, sizeof header) && write(&info.bmiHeader, sizeof(BITMAPINFOHEADER)) && write(pixels, bytes);
            CloseHandle(file);
            if (!ok) DeleteFileW(path.c_str());
        }
    }
    SelectObject(dc, previous); DeleteObject(bitmap); DeleteDC(dc);
    return ok;
}
}
