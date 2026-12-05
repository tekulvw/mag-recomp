#include "observation.h"
#include <fstream>
#include <iostream>
#include <sstream>

using namespace v212_session;
static void save(const std::filesystem::path& path, const std::string& text) {
    const auto temporary = std::filesystem::path(path.wstring() + L".tmp");
    HANDLE file = CreateFileW(temporary.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) throw std::runtime_error("Cannot create session observation");
    DWORD written = 0;
    const bool ok = WriteFile(file, text.data(), static_cast<DWORD>(text.size()), &written, nullptr) && written == text.size();
    CloseHandle(file);
    if (!ok || !MoveFileW(temporary.c_str(), path.c_str())) throw std::runtime_error("Cannot publish session observation");
}
int wmain(int argc, wchar_t** argv) {
    std::filesystem::path directory;
    bool observations = false;
    try {
        std::wstring supervisor, engine_file;
        std::filesystem::path roaming, local;
        DWORD seconds = 0;
        bool display_awake = false;
        std::vector<std::wstring> arguments;
        for (int i = 1; i < argc; ++i) {
            const std::wstring option = argv[i];
            if (option == L"--") { while (++i < argc) arguments.emplace_back(argv[i]); break; }
            if (++i >= argc) throw std::runtime_error("Missing explicit session argument");
            if (option == L"--supervisor") supervisor = argv[i];
            else if (option == L"--engine") engine_file = argv[i];
            else if (option == L"--directory") directory = argv[i];
            else if (option == L"--appdata") roaming = argv[i];
            else if (option == L"--local-appdata") local = argv[i];
            else if (option == L"--display-awake") {
                const std::wstring value = argv[i];
                if (value != L"on" && value != L"off") throw std::runtime_error("Display awake must be explicitly on or off");
                display_awake = value == L"on";
            }
            else if (option == L"--seconds") {
                size_t consumed = 0; const auto value = std::stoul(argv[i], &consumed);
                if (consumed != std::wstring(argv[i]).size() || !value || value > 900) throw std::runtime_error("Invalid session bound");
                seconds = static_cast<DWORD>(value);
            } else throw std::runtime_error("Unknown session argument");
        }
        if (!seconds || !std::filesystem::path(supervisor).is_absolute() ||
            !std::filesystem::path(engine_file).is_absolute() || !directory.is_absolute() ||
            !std::filesystem::is_directory(directory) || !std::filesystem::is_empty(directory) ||
            !roaming.is_absolute() || !local.is_absolute() ||
            !std::filesystem::is_directory(roaming) || !std::filesystem::is_directory(local))
            throw std::runtime_error("Explicit images, private app-data folders and a new empty session directory are required");
        if (!SetEnvironmentVariableW(L"APPDATA", roaming.c_str()) || !SetEnvironmentVariableW(L"LOCALAPPDATA", local.c_str()))
            throw std::runtime_error("Cannot isolate session app data");
        save(directory / "owner.json", "{\"pid\":" + std::to_string(GetCurrentProcessId()) +
            ",\"display_awake\":" + (display_awake ? "true" : "false") + "}\n");
        observations = true;
        DisplayAwake display(display_awake);
        if (!display.active()) throw std::runtime_error("Cannot hold the owned test display awake");
        Session session;
        const ULONGLONG until = GetTickCount64() + static_cast<ULONGLONG>(seconds) * 1000;
        if (!session.start(supervisor, arguments)) throw std::runtime_error("Owned supervisor startup failed");
        save(directory / "started.json", "{\"supervisor_pid\":" + std::to_string(session.root().pid) + "}\n");
        Process engine;
        while (GetTickCount64() < until && !engine.handle && session.active_count()) {
            const auto request = directory / "request.txt";
            if (std::filesystem::exists(request)) {
                if (std::filesystem::file_size(request) > 128) throw std::runtime_error("Oversized startup request");
                std::ifstream stream(request); unsigned long long sequence = 0; std::string operation, extra;
                if (!(stream >> sequence >> operation) || !sequence || operation != "close" || (stream >> extra))
                    throw std::runtime_error("Only explicit close is available before engine readiness");
                stream.close(); std::filesystem::remove(request);
                if (!session.finish(2000)) throw std::runtime_error("Owned startup cleanup failed");
                save(directory / ("reply-" + std::to_string(sequence) + ".txt"), "closed\n");
                save(directory / "finished.json", "{\"reason\":\"close\",\"remaining\":0}\n");
                return 0;
            }
            engine = session.engine(engine_file); Sleep(10);
        }
        if (!engine.handle && !session.active_count()) throw std::runtime_error("Supervisor exited before engine readiness");
        if (!engine.handle) throw std::runtime_error("Exact owned engine was not observed within the session bound");
        save(directory / "ready.json", "{\"supervisor_pid\":" + std::to_string(session.root().pid) +
             ",\"engine_pid\":" + std::to_string(engine.pid) + "}\n");
        unsigned long long last = 0;
        std::string reason = "deadline";
        while (GetTickCount64() < until) {
            if (!engine.alive()) { reason = "engine-exited"; break; }
            const auto request = directory / "request.txt";
            if (std::filesystem::exists(request)) {
                if (std::filesystem::file_size(request) > 128) throw std::runtime_error("Oversized explicit session request");
                std::ifstream stream(request); std::string line; std::getline(stream, line); stream.close();
                std::filesystem::remove(request);
                std::istringstream input(line); unsigned long long sequence = 0; std::string operation, extra;
                if (!(input >> sequence >> operation) || sequence <= last) throw std::runtime_error("Invalid or replayed session request");
                std::string result;
                if (operation == "overlap") {
                    unsigned first = 0, second = 0, lead = 0, hold = 0;
                    if (!(input >> first >> second >> lead >> hold) || first > 255 || second > 255 ||
                        lead > max_key_hold_ms || hold > max_key_hold_ms || (input >> extra))
                        throw std::runtime_error("Invalid explicit overlapping key request");
                    const auto sent = overlap(session, engine, static_cast<WORD>(first), static_cast<WORD>(second), lead, hold);
                    result = "down=" + std::to_string(sent.down_queued) + " up=" + std::to_string(sent.up_queued) +
                        " paused=" + std::to_string(sent.paused);
                } else if (operation == "press") {
                    unsigned key = 0, milliseconds = 0;
                    if (!(input >> key >> milliseconds) || key > 255 || milliseconds > max_key_hold_ms || (input >> extra))
                        throw std::runtime_error("Invalid explicit key request");
                    const auto sent = press(session, engine, static_cast<WORD>(key), milliseconds);
                    result = "down=" + std::to_string(sent.down_queued) + " up=" + std::to_string(sent.up_queued) +
                        " paused=" + std::to_string(sent.paused);
                } else {
                    if (input >> extra) throw std::runtime_error("Unexpected session request argument");
                    if (operation == "focus") result = focus(session, engine) ? "focused" : "paused";
                    else if (operation == "capture" || operation == "capture-gpu") result = capture(session, engine,
                        directory / ("capture-" + std::to_string(sequence) + ".bmp"), operation == "capture-gpu") ? "captured" : "paused";
                    else if (operation == "close") { reason = "close"; result = "closed"; }
                    else throw std::runtime_error("Unknown explicit session request");
                }
                last = sequence;
                if (operation == "close") {
                    if (!session.finish(2000)) throw std::runtime_error("Owned cleanup failed");
                }
                save(directory / ("reply-" + std::to_string(sequence) + ".txt"), result + "\n");
                if (operation == "close") break;
            }
            Sleep(10);
        }
        if (!session.finish(2000)) throw std::runtime_error("Owned cleanup failed");
        save(directory / "finished.json", "{\"reason\":\"" + reason + "\",\"remaining\":0}\n");
        return 0;
    } catch (const std::exception& error) {
        if (observations) {
            try { save(directory / "failed.txt", std::string(error.what()) + "\n"); } catch (...) {}
        }
        std::cerr << error.what() << '\n'; return 1;
    }
}
