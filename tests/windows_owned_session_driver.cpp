#include "../tools/windows_session/owned_session.h"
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
int wmain(int argc, wchar_t** argv) {
    if (argc != 3) return 2;
    const std::wstring mode = argv[1], file = argv[2];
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
            require(session.start(file, {mode == L"root-exit" ? L"--root-exit" : L"--supervisor"}), "owned fixture startup");
            if (mode == L"root-exit") require(WaitForSingleObject(session.root().handle, 3000) == WAIT_OBJECT_0, "root did not exit");
            Process engine;
            const ULONGLONG until = GetTickCount64() + 3000;
            while (GetTickCount64() < until && !engine.pid) { engine = session.engine(file); Sleep(5); }
            require(engine.pid && engine.pid != session.root().pid && engine.pid != other.pid, "unique owned engine not selected");
            engine = Process{};
            Process foreign = session.engine(file + L".other");
            require(!foreign.pid, "different executable accepted");
            require(session.finish(20), "owned tree cleanup failed");
            require(session.active_count() == 0, "child survived cleanup");
            if (other.handle) require(WaitForSingleObject(other.handle, 0) == WAIT_TIMEOUT, "unrelated process was stopped");
        }
        finish_other();
        std::wcout << L"PASS " << mode << L"\n"; return 0;
    } catch (const std::exception& error) {
        finish_other();
        std::cerr << error.what() << '\n'; return 1;
    }
}
