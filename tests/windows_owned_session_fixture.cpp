#include <windows.h>
#include <filesystem>
#include <string>
#include <vector>
int wmain(int argc, wchar_t** argv) {
    if (argc < 2) return 2;
    const std::wstring mode = argv[1];
    if (mode == L"--engine") { Sleep(60000); return 0; }
    if (mode == L"--external") {
        if (argc != 3) return 5;
        const ULONGLONG until = GetTickCount64() + 10000;
        while (!std::filesystem::exists(argv[2]) && GetTickCount64() < until) Sleep(5);
        return 0;
    }
    wchar_t self[32768]{};
    if (!GetModuleFileNameW(nullptr, self, 32768)) return 3;
    std::wstring cmd = L"\"" + std::wstring(self) + L"\" --engine";
    STARTUPINFOW si{}; si.cb = sizeof si;
    PROCESS_INFORMATION pi{};
    if (!CreateProcessW(self, cmd.data(), nullptr, nullptr, FALSE, 0, nullptr, nullptr, &si, &pi)) return 4;
    CloseHandle(pi.hThread);
    if (mode == L"--root-exit") { CloseHandle(pi.hProcess); return 0; }
    WaitForSingleObject(pi.hProcess, 60000);
    CloseHandle(pi.hProcess);
    return 0;
}
