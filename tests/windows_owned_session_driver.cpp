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
static HWND fixture_window(DWORD pid, bool modal_only = false) {
    struct Search { DWORD pid; HWND window; HWND modal; } search{pid, nullptr, nullptr};
    EnumWindows([](HWND window, LPARAM pointer) -> BOOL {
        auto* value = reinterpret_cast<Search*>(pointer);
        DWORD id = 0; GetWindowThreadProcessId(window, &id);
        if (id == value->pid && IsWindowVisible(window) &&
            (!value->window || GetWindow(window, GW_OWNER))) value->window = window;
        if (id == value->pid && IsWindowVisible(window)) {
            wchar_t title[128]{}; GetWindowTextW(window, title, 128);
            if (std::wstring(title) == L"Synthetic account prompt") value->modal = window;
        }
        return TRUE;
    }, reinterpret_cast<LPARAM>(&search));
    return modal_only ? search.modal : search.modal ? search.modal : search.window;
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
    const bool visual = mode == L"chord" || mode == L"chord-focus-loss" || mode == L"chord-invalid" || mode == L"capture" || mode == L"capture-gpu" || mode == L"input" || mode == L"focus-loss" || mode == L"hold" || mode == L"occlusion" || mode == L"occlusion-gpu" || mode == L"modal" || mode == L"foreign" || mode == L"foreign-gpu" || mode == L"raw-input";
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
        DisplayAwake display(visual);
        require(display.active(), "fixture display request failed");
        Session session;
        if (mode == L"startup-failure") {
            require(!session.start(file + L".absent.exe", {}), "missing startup accepted");
            require(session.active_count() == 0, "failed startup left a child");
        } else {
            if (mode == L"unrelated") other = external(file, stop.wstring());
            const auto role = mode == L"root-exit" ? L"--root-exit" :
                mode == L"nested-job" ? L"--nested-supervisor" :
                mode == L"capture" ? L"--no-print-window-supervisor" :
                mode == L"modal" ? L"--modal-supervisor" :
                mode == L"chord-focus-loss" ? L"--drop-chord-supervisor" :
                mode == L"chord-focus-loss" ? L"--drop-chord-supervisor" :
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
                while (!window && GetTickCount64() < window_until) { window = fixture_window(engine.pid, mode == L"modal"); Sleep(5); }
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
                if (mode == L"capture-gpu") {
                    const auto input = press(session, engine, L'A', 120);
                    require(input.down_queued == 1 && input.up_queued == 1 && event_seen(window, L"v212.up"),
                        "invented GPU fixture did not receive and release its key");
                }
                if (mode == L"chord" || mode == L"chord-focus-loss" || mode == L"chord-invalid") {
                    if (mode == L"chord-invalid") {
                        for (const auto input : {overlap(session, engine, L'A', L'A', 300, 900),
                             overlap(session, engine, L'A', VK_CONTROL, 300, 900),
                             overlap(session, engine, L'A', L'S', 4900, 200),
                             overlap(session, engine, L'A', L'S', 300, 0)})
                            require(input.paused && !input.down_queued && !input.up_queued, "invalid chord inserted keys");
                    } else {
                        const auto input = overlap(session, engine, L'A', L'S', 300, 900);
                        require(input.down_queued == 2 && input.up_queued == 2, "both chord edges were not queued");
                        require(event_seen(window, L"v212.chord-overlap"), "physical Raw Input keys did not overlap");
                        require(!(GetAsyncKeyState(L'A') & 0x8000) && !(GetAsyncKeyState(L'S') & 0x8000), "chord left an inserted key held");
                        if (mode == L"chord-focus-loss") require(input.paused && engine.alive(), "chord focus loss failed to pause live process");
                        else {
                            require(!input.paused && event_seen(window, L"v212.chord-up"), "chord raw releases did not reach fixture");
                            const auto released_until = GetTickCount64() + 1000;
                            while (reinterpret_cast<ULONG_PTR>(GetPropW(window, L"v212.chord-up")) != 3 &&
                                   GetTickCount64() < released_until) Sleep(5);
                            require(reinterpret_cast<ULONG_PTR>(GetPropW(window, L"v212.chord-up")) == 3, "wrong Raw Input chord releases");
                            const auto lead = reinterpret_cast<ULONG_PTR>(GetPropW(window, L"v212.chord-lead"));
                            const auto duration = reinterpret_cast<ULONG_PTR>(GetPropW(window, L"v212.chord-duration"));
                            require(lead >= 250 && lead <= 600 && duration >= 1100 && duration <= 1800, "chord native timing differs");
                        }
                    }
                    require(session.finish(2000) && !engine.alive(), "chord normal cleanup failed");
                    record("PASS " + std::string(mode.begin(), mode.end()));
                    std::wcout << L"PASS " << mode << L"\n"; return 0;
                }
                if (mode == L"foreign" || mode == L"foreign-gpu") {
                    HWND foreign = CreateWindowExW(WS_EX_TOPMOST, L"STATIC", L"Foreign synthetic window",
                        WS_POPUP | WS_VISIBLE, 240, 240, 200, 120, nullptr, nullptr, nullptr, nullptr);
                    require(foreign != nullptr, "foreign window creation failed");
                    const bool front = fixture_front(foreign);
                    const auto input = front ? press(session, engine, L'A', 80) : InputResult{};
                    const auto chord = front ? overlap(session, engine, L'A', L'S', 80, 80) : InputResult{};
                    const auto path = std::filesystem::path(stop.wstring() + L".bmp");
                    const bool copied = front && capture(session, engine, path, mode == L"foreign-gpu");
                    DestroyWindow(foreign);
                    require(front, "foreign foreground fixture unavailable");
                    require(input.paused && !input.down_queued && !input.up_queued &&
                        chord.paused && !chord.down_queued && !chord.up_queued && !copied &&
                        !std::filesystem::exists(path), "foreign target received owned input or capture");
                    require(session.finish(2000), "foreign-target fixture cleanup failed");
                    record("PASS " + std::string(mode.begin(), mode.end())); std::wcout << L"PASS " << mode << L"\n"; return 0;
                }
                if (mode == L"occlusion" || mode == L"occlusion-gpu") {
                    POINT origin{}; require(ClientToScreen(window, &origin) != 0, "fixture client origin missing");
                    HWND overlay = CreateWindowExW(WS_EX_TOPMOST | WS_EX_NOACTIVATE, L"STATIC", L"foreign fixture",
                        WS_POPUP | WS_VISIBLE, origin.x + 8, origin.y + 8, 40, 40, nullptr, nullptr, nullptr, nullptr);
                    require(overlay != nullptr, "foreign fixture overlay failed");
                    const auto path = std::filesystem::path(stop.wstring() + L".bmp");
                    const bool copied = capture(session, engine, path, mode == L"occlusion-gpu");
                    DestroyWindow(overlay);
                    if (copied) std::filesystem::remove(path);
                    require(!copied && !std::filesystem::exists(path), "foreign overlay must pause visible capture without writing a frame");
                    require(session.finish(2000), "occluded fixture cleanup failed");
                    record("PASS " + std::string(mode.begin(), mode.end()));
                    std::wcout << L"PASS " << mode << L"\n"; return 0;
                }
                if (mode == L"capture" || mode == L"capture-gpu" || mode == L"modal") {
                    const auto image = std::filesystem::path(stop.wstring() + L".bmp");
                    bool copied = false;
                    const ULONGLONG capture_until = GetTickCount64() + 3000;
                    do {
                        copied = capture(session, engine, image, mode == L"capture-gpu");
                        if (copied || mode != L"capture-gpu") break;
                        Sleep(10);
                    } while (GetTickCount64() < capture_until);
                    if (!copied) {
                        std::string why = "owned window capture missing; expected=" + std::to_string(reinterpret_cast<ULONG_PTR>(window)) +
                            " selected=" + std::to_string(reinterpret_cast<ULONG_PTR>(owned_window(session, engine))) +
                            " foreground=" + std::to_string(reinterpret_cast<ULONG_PTR>(GetForegroundWindow()));
                        if (mode == L"capture-gpu") why += " gpu=" + gpu_observation_error;
                        for (HWND above = GetWindow(window, GW_HWNDPREV); above; above = GetWindow(above, GW_HWNDPREV)) {
                            if (!IsWindowVisible(above)) continue;
                            DWORD pid = 0; GetWindowThreadProcessId(above, &pid);
                            RECT rect{}; GetWindowRect(above, &rect);
                            why += " above-pid=" + std::to_string(pid) + " rect=" + std::to_string(rect.left) + "," +
                                std::to_string(rect.top) + "," + std::to_string(rect.right) + "," + std::to_string(rect.bottom);
                        }
                        throw std::runtime_error(why);
                    }
                    std::ifstream stream(image, std::ios::binary);
                    BITMAPFILEHEADER header{}; BITMAPINFOHEADER info{};
                    stream.read(reinterpret_cast<char*>(&header), sizeof header);
                    stream.read(reinterpret_cast<char*>(&info), sizeof info);
                    require(header.bfType == 0x4d42 && info.biBitCount == 32 && info.biWidth > 0 && info.biHeight < 0, "invalid owned BMP");
                    stream.seekg(header.bfOffBits + ((-info.biHeight / 2) * info.biWidth + info.biWidth / 2) * 4);
                    unsigned char color[4]{}; stream.read(reinterpret_cast<char*>(color), 4);
                    require(color[0] == 211 && color[1] == 101 && color[2] == 19, "fixture pixel did not reach observation");
                    stream.close(); std::filesystem::remove(image);
                    if (mode == L"modal") {
                        const auto input = press(session, engine, L'A', 80);
                        require(input.down_queued == 1 && input.up_queued == 1 &&
                            event_seen(window, L"v212.down") && event_seen(window, L"v212.up"), "owned modal did not receive native input");
                    }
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
                    if (mode == L"raw-input") {
                        require(event_seen(window, L"v212.raw-down") && event_seen(window, L"v212.raw-up"), "Raw Input keyboard edges did not reach fixture");
                        require(reinterpret_cast<ULONG_PTR>(GetPropW(window, L"v212.raw-down")) == 0x1f &&
                            reinterpret_cast<ULONG_PTR>(GetPropW(window, L"v212.raw-up")) == 0x1f,
                            "Raw Input MakeCode did not identify physical A");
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
