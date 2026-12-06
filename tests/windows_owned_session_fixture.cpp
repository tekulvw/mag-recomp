#include <windows.h>
#include <filesystem>
#include <fstream>
#include <string>
#include <vector>
static bool drop_focus = false;
static bool no_print = false;
static bool drop_chord = false;
static ULONGLONG chord_start = 0;
static ULONGLONG key_down_time = 0;
static unsigned paint_generation = 0;
static LRESULT CALLBACK window_proc(HWND window, UINT message, WPARAM w, LPARAM l) {
    if (message == WM_INPUT) {
        RAWINPUT raw{}; UINT size = sizeof raw;
        if (GetRawInputData(reinterpret_cast<HRAWINPUT>(l), RID_INPUT, &raw, &size, sizeof(RAWINPUTHEADER)) != UINT(-1) &&
            raw.header.dwType == RIM_TYPEKEYBOARD) {
            const auto& key = raw.data.keyboard;
            if (key.MakeCode == 0x1e || key.MakeCode == 0x1f) {
                const ULONG_PTR bit = key.MakeCode == 0x1e ? 1 : 2;
                if (key.Flags & RI_KEY_BREAK) {
                    const auto prior = reinterpret_cast<ULONG_PTR>(GetPropW(window, L"v212.chord-up"));
                    SetPropW(window, L"v212.chord-up", reinterpret_cast<HANDLE>(prior | bit));
                    if (bit == 1) SetPropW(window, L"v212.chord-duration", reinterpret_cast<HANDLE>(GetTickCount64() - chord_start));
                } else if (bit == 1) chord_start = GetTickCount64();
                else if (GetAsyncKeyState(L'A') & 0x8000) {
                    SetPropW(window, L"v212.chord-overlap", reinterpret_cast<HANDLE>(1));
                    SetPropW(window, L"v212.chord-lead", reinterpret_cast<HANDLE>(GetTickCount64() - chord_start));
                    if (drop_chord) ShowWindow(window, SW_MINIMIZE);
                }
            }
            SetPropW(window, (key.Flags & RI_KEY_BREAK) ? L"v212.raw-up" : L"v212.raw-down",
                reinterpret_cast<HANDLE>(static_cast<ULONG_PTR>(key.MakeCode) + 1));
        }
    }
    if (no_print && (message == WM_PRINT || message == WM_PRINTCLIENT)) return 0;
    if (message == WM_TIMER) { ++paint_generation; InvalidateRect(window, nullptr, FALSE); return 0; }
    if (message == WM_KEYUP) {
        SetPropW(window, L"v212.up", reinterpret_cast<HANDLE>(1));
        SetPropW(window, L"v212.duration", reinterpret_cast<HANDLE>(static_cast<ULONG_PTR>(GetTickCount64() - key_down_time)));
        return 0;
    }
    if (message == WM_KEYDOWN) {
        if (!GetPropW(window, L"v212.down")) key_down_time = GetTickCount64();
        SetPropW(window, L"v212.down", reinterpret_cast<HANDLE>(1));
        if (drop_focus || (drop_chord && w == 'S')) ShowWindow(window, SW_MINIMIZE);
    }
    if (message == WM_CLOSE) { DestroyWindow(window); return 0; }
    if (message == WM_DESTROY) { PostQuitMessage(0); return 0; }
    if (message == WM_PAINT || message == WM_PRINTCLIENT) {
        PAINTSTRUCT paint{};
        HDC dc = message == WM_PAINT ? BeginPaint(window, &paint) : reinterpret_cast<HDC>(w);
        RECT rect{}; GetClientRect(window, &rect);
        HBRUSH brush = CreateSolidBrush(RGB(19, 101, 211));
        FillRect(dc, &rect, brush); DeleteObject(brush);
        RECT marker{8, 8, 24, 24};
        HBRUSH marker_brush = CreateSolidBrush((paint_generation & 1) ? RGB(255, 255, 255) : RGB(0, 0, 0));
        FillRect(dc, &marker, marker_brush); DeleteObject(marker_brush);
        if (message == WM_PAINT) EndPaint(window, &paint);
        return 0;
    }
    return DefWindowProcW(window, message, w, l);
}
static int run_window(bool drop, bool skip_print, bool modal) {
    drop_focus = drop;
    no_print = skip_print;
    WNDCLASSW type{}; type.hInstance = GetModuleHandleW(nullptr);
    type.lpfnWndProc = window_proc; type.lpszClassName = L"V212SyntheticSessionWindow";
    if (!RegisterClassW(&type)) return 6;
    HWND window = CreateWindowW(type.lpszClassName, L"2.12 synthetic fixture", WS_OVERLAPPEDWINDOW,
        200, 200, 320, 200, nullptr, nullptr, type.hInstance, nullptr);
    if (!window) return 7;
    RAWINPUTDEVICE keyboard{1, 6, 0, window};
    if (!RegisterRawInputDevices(&keyboard, 1, sizeof keyboard)) return 13;
    ShowWindow(window, SW_SHOW); UpdateWindow(window); SetForegroundWindow(window);
    SetTimer(window, 1, 16, nullptr); // Present fresh invented pixels for GPU capture freshness checks.
    if (modal) {
        HWND popup = CreateWindowW(type.lpszClassName, L"Synthetic account prompt", WS_POPUP | WS_CAPTION | WS_SYSMENU,
            240, 240, 260, 160, window, nullptr, type.hInstance, nullptr);
        if (!popup) return 12;
        EnableWindow(window, FALSE);
        ShowWindow(popup, SW_SHOW); UpdateWindow(popup); SetForegroundWindow(popup);
    }
    MSG message{};
    while (GetMessageW(&message, nullptr, 0, 0) > 0) { TranslateMessage(&message); DispatchMessageW(&message); }
    UnregisterClassW(type.lpszClassName, type.hInstance);
    return 0;
}
int wmain(int argc, wchar_t** argv) {
    if (argc < 2) return 2;
    const std::wstring mode = argv[1];
    if (mode == L"--exit-supervisor") return 11;
    if (mode == L"--idle-supervisor") { Sleep(60000); return 0; }
    if (mode == L"--environment-supervisor") {
        wchar_t roaming[32768]{}, local[32768]{};
        if (!GetEnvironmentVariableW(L"APPDATA", roaming, 32768) ||
            !GetEnvironmentVariableW(L"LOCALAPPDATA", local, 32768)) return 10;
        const auto path = std::filesystem::path(roaming) / "observed-local.txt";
        std::ofstream stream(path);
        const auto utf8 = std::filesystem::path(local).u8string();
        stream.write(reinterpret_cast<const char*>(utf8.data()), static_cast<std::streamsize>(utf8.size()));
    }
    if (mode == L"--task" && argc == 4) {
        std::ofstream(std::filesystem::path(argv[2])) << GetCurrentProcessId();
        const auto until = GetTickCount64() + 10000;
        while (!std::filesystem::exists(argv[3]) && GetTickCount64() < until) Sleep(5);
        return 0;
    }
    if (mode == L"--drop-chord-engine") { drop_chord = true; return run_window(false, false, false); }
    if (mode == L"--window-engine" || mode == L"--drop-window-engine" || mode == L"--no-print-window-engine" || mode == L"--modal-engine")
        return run_window(mode == L"--drop-window-engine", mode == L"--no-print-window-engine", mode == L"--modal-engine");
    if (mode == L"--engine") { Sleep(60000); return 0; }
    if (mode == L"--external") {
        if (argc != 3) return 5;
        const ULONGLONG until = GetTickCount64() + 10000;
        while (!std::filesystem::exists(argv[2]) && GetTickCount64() < until) Sleep(5);
        return 0;
    }
    wchar_t self[32768]{};
    if (!GetModuleFileNameW(nullptr, self, 32768)) return 3;
    std::wstring child = mode == L"--drop-chord-supervisor" ? L"--drop-chord-engine" :
        mode == L"--window-supervisor" ? L"--window-engine" :
        mode == L"--modal-supervisor" ? L"--modal-engine" :
        mode == L"--no-print-window-supervisor" ? L"--no-print-window-engine" :
        mode == L"--drop-window-supervisor" ? L"--drop-window-engine" : L"--engine";
    std::wstring cmd = L"\"" + std::wstring(self) + L"\" " + child;
    STARTUPINFOW si{}; si.cb = sizeof si;
    PROCESS_INFORMATION pi{};
    const bool nested = mode == L"--nested-supervisor";
    HANDLE job = nullptr;
    if (nested) {
        job = CreateJobObjectW(nullptr, nullptr);
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        if (!job || !SetInformationJobObject(job, JobObjectExtendedLimitInformation, &limits, sizeof limits)) return 8;
    }
    if (!CreateProcessW(self, cmd.data(), nullptr, nullptr, FALSE, nested ? CREATE_SUSPENDED : 0,
                        nullptr, nullptr, &si, &pi)) return 4;
    if (nested) {
        if (!AssignProcessToJobObject(job, pi.hProcess)) {
            TerminateProcess(pi.hProcess, 9); WaitForSingleObject(pi.hProcess, 2000);
            CloseHandle(pi.hThread); CloseHandle(pi.hProcess); CloseHandle(job); return 9;
        }
        ResumeThread(pi.hThread);
    }
    CloseHandle(pi.hThread);
    if (mode == L"--root-exit") { CloseHandle(pi.hProcess); return 0; }
    WaitForSingleObject(pi.hProcess, 60000);
    CloseHandle(pi.hProcess);
    if (job) CloseHandle(job);
    return 0;
}
