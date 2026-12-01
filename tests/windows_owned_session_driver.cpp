#include "../tools/windows_session/observation.h"
#include <cstring>
#include <filesystem>
#include <iostream>
#include <fstream>
#include <stdexcept>
using namespace v212_session;
static void require(bool value, const char* why) { if (!value) throw std::runtime_error(why); }
static Process external(const std::wstring& file, const std::wstring& stop) {
    STARTUPINFOW si{}; si.cb = sizeof si; PROCESS_INFORMATION pi{};
    std::wstring command = quote(file) + L" --external " + quote(stop);
    require(CreateProcessW(file.c_str(), command.data(), nullptr, nullptr, FALSE, 0, nullptr, nullptr, &si, &pi) != 0, "external fixture startup");
    CloseHandle(pi.hThread); return {pi.hProcess, pi.dwProcessId};
}
static HWND fixture_window(DWORD pid) {
    struct Search { DWORD pid; HWND window; } search{pid, nullptr};
    EnumWindows([](HWND window, LPARAM pointer) -> BOOL {
        auto* value = reinterpret_cast<Search*>(pointer);
        DWORD id = 0; GetWindowThreadProcessId(window, &id);
        if (id == value->pid && IsWindowVisible(window)) value->window = window;
        return TRUE;
    }, reinterpret_cast<LPARAM>(&search));
    return search.window;
}
static bool fixture_front(HWND window) {
    const ULONGLONG until = GetTickCount64() + 1000;
    do {
        ShowWindow(window, SW_RESTORE); SetForegroundWindow(window);
        if (GetForegroundWindow() == window) return true;
        Sleep(5);
    } while (GetTickCount64() < until);
    return false;
}
static bool event_seen(HWND window, const wchar_t* key) {
    const ULONGLONG until = GetTickCount64() + 1000;
    while (!GetPropW(window, key) && GetTickCount64() < until) Sleep(5);
    return GetPropW(window, key) != nullptr;
}
int wmain(int argc, wchar_t** argv) {
    if (argc != 3 && argc != 4) return 2;
    std::ofstream report;
    if (argc == 4) {
        report.open(std::filesystem::path(argv[3]), std::ios::out | std::ios::trunc);
        if (!report) return 2;
    }
    const std::wstring mode = argv[1], file = argv[2];
    auto record = [&](const std::string& value) { if (report.is_open()) report << value << '\n'; };
    const bool visual = mode == L"capture" || mode == L"input" || mode == L"focus-loss" || mode == L"hold" || mode == L"occlusion";
    Process other;
    const auto stop = std::filesystem::temp_directory_path() /
        (L"v212-fixture-" + std::to_wstring(GetCurrentProcessId()) + L"-" + std::to_wstring(GetTickCount64()));
    auto finish_other = [&] {
        if (!other.handle) return;
        std::ofstream(stop) << "stop";
        if (WaitForSingleObject(other.handle, 2000) != WAIT_OBJECT_0) {
            TerminateProcess(other.handle, 1);
            WaitForSingleObject(other.handle, 2000);
        }
        std::error_code ignored;
        std::filesystem::remove(stop, ignored);
    };
    try {
        Session session;
        if (mode == L"startup-failure") {
            require(!session.start(file + L".absent.exe", {}), "missing startup accepted");
            require(session.active_count() == 0, "failed startup left a child");
        } else {
            if (mode == L"unrelated") other = external(file, stop.wstring());
            const auto role = mode == L"root-exit" ? L"--root-exit" :
                mode == L"nested-job" ? L"--nested-supervisor" :
                mode == L"capture" ? L"--no-print-window-supervisor" :
                mode == L"focus-loss" ? L"--drop-window-supervisor" : visual ? L"--window-supervisor" : L"--supervisor";
            require(session.start(file, {role}), "owned fixture startup");
            if (mode == L"root-exit") require(WaitForSingleObject(session.root().handle, 3000) == WAIT_OBJECT_0, "root did not exit");
            Process engine;
            const ULONGLONG until = GetTickCount64() + 3000;
            while (GetTickCount64() < until && !engine.pid) { engine = session.engine(file); Sleep(5); }
            require(engine.pid && engine.pid != session.root().pid && engine.pid != other.pid, "unique owned engine not selected");
            if (visual) {
                HWND window = nullptr;
                const ULONGLONG window_until = GetTickCount64() + 2000;
                while (!window && GetTickCount64() < window_until) { window = fixture_window(engine.pid); Sleep(5); }
                require(window != nullptr, "fixture window not observed");
                if (!fixture_front(window)) {
                    require(session.finish(1000), "unavailable-foreground cleanup failed");
                    std::wcout << L"SKIP foreground unavailable\n";
                    record("SKIP foreground unavailable");
                    return 77;
                }
                require(focus(session, engine), "owned foreground operation missing");
                // Windows may still be composing the opening animation after focus succeeds.
                // Wait for the invented window's visible colour, not a fixed delay.
                POINT center{}; RECT client{};
                require(GetClientRect(window, &client) != 0, "fixture client bounds missing");
                center.x = client.right / 2; center.y = client.bottom / 2;
                require(ClientToScreen(window, &center) != 0, "fixture screen point missing");
                const auto painted_until = GetTickCount64() + 2000;
                COLORREF painted = CLR_INVALID;
                do {
                    HDC display = GetDC(nullptr);
                    if (display) { painted = GetPixel(display, center.x, center.y); ReleaseDC(nullptr, display); }
                    if (painted == RGB(19, 101, 211)) break;
                    Sleep(5);
                } while (GetTickCount64() < painted_until);
                require(painted == RGB(19, 101, 211), "invented visible window never finished painting");
                if (mode == L"occlusion") {
                    POINT origin{}; require(ClientToScreen(window, &origin) != 0, "fixture client origin missing");
                    HWND overlay = CreateWindowExW(WS_EX_TOPMOST | WS_EX_NOACTIVATE, L"STATIC", L"foreign fixture",
                        WS_POPUP | WS_VISIBLE, origin.x + 8, origin.y + 8, 40, 40, nullptr, nullptr, nullptr, nullptr);
                    require(overlay != nullptr, "foreign fixture overlay failed");
                    const auto path = std::filesystem::path(stop.wstring() + L".bmp");
                    const bool copied = capture(session, engine, path);
                    DestroyWindow(overlay);
                    if (copied) std::filesystem::remove(path);
                    require(!copied && !std::filesystem::exists(path), "foreign overlay must pause visible capture without writing a frame");
                    require(session.finish(2000), "occluded fixture cleanup failed");
                    record("PASS " + std::string(mode.begin(), mode.end()));
                    std::wcout << L"PASS " << mode << L"\n"; return 0;
                }
                if (mode == L"capture") {
                    const auto image = std::filesystem::path(stop.wstring() + L".bmp");
                    require(capture(session, engine, image), "owned window capture missing");
                    std::ifstream stream(image, std::ios::binary);
                    BITMAPFILEHEADER header{}; BITMAPINFOHEADER info{};
                    stream.read(reinterpret_cast<char*>(&header), sizeof header);
                    stream.read(reinterpret_cast<char*>(&info), sizeof info);
                    require(header.bfType == 0x4d42 && info.biBitCount == 32 && info.biWidth > 0 && info.biHeight < 0, "invalid owned BMP");
                    stream.seekg(header.bfOffBits + ((-info.biHeight / 2) * info.biWidth + info.biWidth / 2) * 4);
                    unsigned char color[4]{}; stream.read(reinterpret_cast<char*>(color), 4);
                    require(color[0] == 211 && color[1] == 101 && color[2] == 19, "fixture pixel did not reach observation");
                    stream.close(); std::filesystem::remove(image);
                } else {
                    const auto input = press(session, engine, L'A', mode == L"focus-loss" ? 300 : mode == L"hold" ? 3200 : 80);
                    require(input.down_queued == 1 && input.up_queued == 1, "owned keyboard queue operation missing");
                    require(event_seen(window, L"v212.down"), "native key did not reach fixture");
                    if (mode == L"focus-loss") {
                        require(input.paused && engine.alive(), "focus loss did not pause a live game");
                        require(!(GetAsyncKeyState(L'A') & 0x8000), "owned key remained held");
                    } else require(event_seen(window, L"v212.up"), "native key release did not reach fixture");
                    if (mode == L"hold") {
                        const auto duration = reinterpret_cast<ULONG_PTR>(GetPropW(window, L"v212.duration"));
                        require(duration >= 3000 && duration <= 5000, "objective-length native hold was not delivered");
                    }
                }
                require(session.finish(2000), "normal fixture close failed");
                require(!engine.alive(), "visible fixture survived normal cleanup");
                DWORD exit_code = 0;
                require(GetExitCodeProcess(engine.handle, &exit_code) && exit_code == 0, "fixture needed forced termination instead of normal close");
                record("PASS " + std::string(mode.begin(), mode.end()));
                std::wcout << L"PASS " << mode << L"\n"; return 0;
            }
            engine = Process{};
            Process foreign = session.engine(file + L".other");
            require(!foreign.pid, "different executable accepted");
            require(session.finish(20), "owned tree cleanup failed");
            require(session.active_count() == 0, "child survived cleanup");
            if (other.handle) require(WaitForSingleObject(other.handle, 0) == WAIT_TIMEOUT, "unrelated process was stopped");
        }
        finish_other();
        record("PASS " + std::string(mode.begin(), mode.end()));
        std::wcout << L"PASS " << mode << L"\n"; return 0;
    } catch (const std::exception& error) {
        finish_other();
        record(error.what());
        std::cerr << error.what() << '\n'; return 1;
    }
}
