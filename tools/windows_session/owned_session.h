#pragma once
#include <windows.h>
#include <filesystem>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace v212_session {
// Process handles retain identity across PID reuse; the unnamed job is never inherited.
struct Process {
    HANDLE handle = nullptr;
    DWORD pid = 0;
    Process() = default;
    Process(HANDLE value, DWORD id) : handle(value), pid(id) {}
    Process(const Process&) = delete;
    Process& operator=(const Process&) = delete;
    Process(Process&& other) noexcept : handle(std::exchange(other.handle, nullptr)), pid(std::exchange(other.pid, 0)) {}
    Process& operator=(Process&& other) noexcept {
        if (this != &other) {
            if (handle) CloseHandle(handle);
            handle = std::exchange(other.handle, nullptr);
            pid = std::exchange(other.pid, 0);
        }
        return *this;
    }
    ~Process() { if (handle) CloseHandle(handle); }
    bool alive() const { return handle && WaitForSingleObject(handle, 0) == WAIT_TIMEOUT; }
};

inline std::wstring quote(const std::wstring& value) {
    std::wstring result = L"\"";
    size_t slashes = 0;
    for (wchar_t c : value) {
        if (c == L'\\') { ++slashes; continue; }
        result.append(c == L'"' ? slashes * 2 + 1 : slashes, L'\\');
        slashes = 0;
        result += c;
    }
    result.append(slashes * 2, L'\\');
    return result + L"\"";
}

class Session {
public:
    Session() {
        job_ = CreateJobObjectW(nullptr, nullptr);
        if (!job_) throw std::runtime_error("Cannot create owned job");
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        if (!SetInformationJobObject(job_, JobObjectExtendedLimitInformation, &limits, sizeof limits)) {
            CloseHandle(job_); job_ = nullptr;
            throw std::runtime_error("Cannot establish owned-job cleanup");
        }
    }
    Session(const Session&) = delete;
    Session& operator=(const Session&) = delete;
    ~Session() {
        if (job_) {
            try { finish(0); } catch (...) { TerminateJobObject(job_, 124); }
            CloseHandle(job_);
        }
    }

    bool start(const std::wstring& file, const std::vector<std::wstring>& arguments) {
        if (root_.handle || !std::filesystem::path(file).is_absolute()) return false;
        std::wstring command = quote(file);
        for (const auto& argument : arguments) command += L" " + quote(argument);
        STARTUPINFOW si{}; si.cb = sizeof si;
        PROCESS_INFORMATION pi{};
        const auto cwd = std::filesystem::path(file).parent_path().wstring();
        if (!CreateProcessW(file.c_str(), command.data(), nullptr, nullptr, FALSE,
                            CREATE_SUSPENDED, nullptr, cwd.c_str(), &si, &pi)) return false;
        Process thread(pi.hThread, 0);
        root_ = Process(pi.hProcess, pi.dwProcessId);
        if (!AssignProcessToJobObject(job_, root_.handle)) {
            TerminateProcess(root_.handle, 125); // Our suspended process has never executed.
            WaitForSingleObject(root_.handle, 5000);
            root_ = Process{};
            return false;
        }
        if (ResumeThread(thread.handle) == static_cast<DWORD>(-1)) {
            TerminateJobObject(job_, 125);
            WaitForSingleObject(root_.handle, 5000);
            return false;
        }
        return true;
    }

    bool owns(HANDLE process) const {
        BOOL member = FALSE;
        return process && IsProcessInJob(process, job_, &member) && member;
    }
    DWORD active_count() const {
        JOBOBJECT_BASIC_ACCOUNTING_INFORMATION info{};
        if (!QueryInformationJobObject(job_, JobObjectBasicAccountingInformation, &info, sizeof info, nullptr))
            throw std::runtime_error("Cannot observe owned job");
        return info.ActiveProcesses;
    }
    std::vector<DWORD> processes() const {
        // The SDK's nested child jobs remain inside this owning job's process list.
        std::vector<ULONG_PTR> memory(128);
        for (;;) {
            auto* list = reinterpret_cast<JOBOBJECT_BASIC_PROCESS_ID_LIST*>(memory.data());
            if (QueryInformationJobObject(job_, JobObjectBasicProcessIdList, list,
                                          static_cast<DWORD>(memory.size() * sizeof(ULONG_PTR)), nullptr)) {
                std::vector<DWORD> result;
                for (DWORD i = 0; i < list->NumberOfProcessIdsInList; ++i)
                    result.push_back(static_cast<DWORD>(list->ProcessIdList[i]));
                return result;
            }
            if (GetLastError() != ERROR_MORE_DATA || memory.size() >= 65536)
                throw std::runtime_error("Cannot enumerate owned job");
            memory.resize(memory.size() * 2);
        }
    }
    Process engine(const std::wstring& expected_file) const {
        Process selected;
        for (DWORD pid : processes()) {
            if (pid == root_.pid) continue;
            Process candidate(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, FALSE, pid), pid);
            if (!candidate.alive() || !owns(candidate.handle)) continue;
            std::wstring path(32768, L'\0');
            DWORD length = static_cast<DWORD>(path.size());
            if (!QueryFullProcessImageNameW(candidate.handle, 0, path.data(), &length)) continue;
            path.resize(length);
            if (CompareStringOrdinal(path.c_str(), -1, expected_file.c_str(), -1, TRUE) != CSTR_EQUAL) continue;
            if (selected.handle) return {}; // Setup or another game instance: no ambiguous input target.
            selected = std::move(candidate);
        }
        return selected;
    }
    bool finish(DWORD grace_ms) {
        std::vector<Process> retained;
        for (DWORD pid : processes()) {
            Process process(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, FALSE, pid), pid);
            if (owns(process.handle)) retained.push_back(std::move(process));
        }
        EnumWindows([](HWND window, LPARAM value) -> BOOL {
            auto* self = reinterpret_cast<Session*>(value);
            DWORD pid = 0; GetWindowThreadProcessId(window, &pid);
            Process process(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid), pid);
            if (self->owns(process.handle)) PostMessageW(window, WM_CLOSE, 0, 0);
            return TRUE;
        }, reinterpret_cast<LPARAM>(this));
        const ULONGLONG until = GetTickCount64() + grace_ms;
        while (active_count() && GetTickCount64() < until) Sleep(5);
        if (active_count() && !TerminateJobObject(job_, 124)) return false;
        const ULONGLONG reap_until = GetTickCount64() + 5000;
        while (active_count() && GetTickCount64() < reap_until) Sleep(5);
        for (const auto& process : retained) {
            const auto now = GetTickCount64();
            if (WaitForSingleObject(process.handle, static_cast<DWORD>(now < reap_until ? reap_until - now : 0)) != WAIT_OBJECT_0)
                return false;
        }
        return active_count() == 0;
    }
    const Process& root() const { return root_; }
private:
    HANDLE job_ = nullptr;
    Process root_;
};
}
