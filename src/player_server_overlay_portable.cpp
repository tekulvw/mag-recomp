#include "player_server_overlay_portable.h"
#include "player_server_lookup.h"
#include "player_archive.h"
#include "player_sha256.h"
#include "sdata_decrypt.h"
#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <future>
#include <memory>
#include <random>
#include <sstream>
#include <thread>
#include <stdexcept>
#include <system_error>
#include <vector>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
#pragma comment(lib, "ws2_32.lib")
#else
#include <arpa/inet.h>
#include <netdb.h>
#include <sys/socket.h>
#endif

namespace fs = std::filesystem;

namespace {
#ifdef MAG_RETAIL_V212
const char *const archive_path = "game/BCUS98110/USRDIR/tpps.psarc.sdat";
// This is already the authoritative installed archive; v1's additional
// installed copy is a separate cache and must not be applied to this target.
const char *const installed_archive_path = nullptr;
#else
const char *const archive_path = "PS3_GAME/USRDIR/run/mag/ps3/game.psarc.sdat";
const char *const installed_archive_path = "game/BCUS98110/USRDIR/game.psarc.sdat";
#endif
const char *const settings_member = "/run/mag/ps3/settings/maglocalsettings.lua";
const uint64_t archive_limit = 512ull * 1024 * 1024;

struct ArchiveProblem : std::runtime_error { using std::runtime_error::runtime_error; };
void require(bool ok, const std::string &message) { if (!ok) throw std::runtime_error(message); }
void require_archive(bool ok, const std::string &message) { if (!ok) throw ArchiveProblem(message); }

std::vector<uint8_t> read_all(const fs::path &path, uint64_t limit) {
    std::error_code error;
    require(fs::is_regular_file(fs::symlink_status(path, error)), "Not an ordinary file: " + path.string());
    auto size = fs::file_size(path, error);
    require(!error && size <= limit, "File is unreadable or too large: " + path.string());
    std::ifstream in(path, std::ios::binary);
    std::vector<uint8_t> bytes(size);
    require(in.read(reinterpret_cast<char *>(bytes.data()), std::streamsize(size)) && in.gcount() == std::streamsize(size),
            "Cannot read " + path.string());
    return bytes;
}

void write_new(const fs::path &path, const std::string &bytes) {
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    out.write(bytes.data(), std::streamsize(bytes.size()));
    out.close();
    require(bool(out), "Cannot write " + path.string());
}

std::string sha(const std::vector<uint8_t> &bytes) { return mag::sha256_hex(bytes.data(), bytes.size()); }

std::vector<uint8_t> decoded_archive(std::vector<uint8_t> raw) {
    if (raw.size() < 4 || std::memcmp(raw.data(), "NPD\0", 4)) return raw;
    size_t length = 0;
    uint8_t *plain = sdata_decrypt(raw.data(), raw.size(), &length);
    const bool valid = plain && length <= archive_limit;
    std::vector<uint8_t> decoded;
    if (valid) decoded.assign(plain, plain + length);
    free(plain);
    require_archive(valid, "The game settings archive could not be decoded.");
    return decoded;
}

bool is_ipv4(const std::string &text) { in_addr address{}; return inet_pton(AF_INET, text.c_str(), &address) == 1; }

// Whether a name's address can be a server: a blocking or broken DNS answers with 0.0.0.0, this
// computer, or a multicast, reserved or broadcast address. Private network addresses are fine.
bool can_be_server(const std::string &host, const std::string &address) {
    in_addr parsed{};
    if (inet_pton(AF_INET, address.c_str(), &parsed) != 1) return false;
    const unsigned first = ntohl(parsed.s_addr) >> 24;
    std::string name = host;
    for (char &c : name) if (c >= 'A' && c <= 'Z') c = char(c - 'A' + 'a');
    return first != 0 && first < 224 && (first != 127 || name == "localhost");
}

// The name's usable addresses; none when the lookup fails. With an address to go on with, one try
// must answer within five seconds (a lookup cannot be stopped, so a late one ends by itself,
// unheard). Without one, a failed lookup is tried again (player_server_lookup.h).
std::vector<std::string> usable_addresses(const mag::ServerLookup &lookup, const std::string &host, bool can_go_on) {
    std::vector<std::string> found;
    const auto usable = [&host](std::vector<std::string> answer) {
        std::erase_if(answer, [&](const std::string &address) { return !can_be_server(host, address); });
        return answer;
    };
    if (can_go_on) {
        auto answer = std::make_shared<std::promise<std::vector<std::string>>>();
        auto ready = answer->get_future();
        std::thread([answer, lookup, host] {
            try { answer->set_value(lookup(host)); } catch (...) { answer->set_value({}); }
        }).detach();
        if (ready.wait_for(std::chrono::seconds(5)) == std::future_status::ready) found = usable(ready.get());
    } else {
        try {
            mag::look_up_server(host, [&] { found = usable(lookup(host)); return found.empty() ? std::string() : found.front(); });
        } catch (const mag::ServerLookupFailed &) {}  // the caller says so, once the game files are known to be good
    }
    return found;
}

std::string identity(const fs::path &source, const mag::ServerChoice &choice, const std::string &member) {
    std::string result = "layout=runtime-file-overlay-v2\nsource=" + source.generic_string() + "\nserver_address=" + choice.server_address +
           "\ntcp_port=" + std::to_string(choice.tcp_port) + "\nudp_port=" + std::to_string(choice.udp_port) +
           "\nmember_sha256=" + member + "\nconnection_profile=" +
           (choice.np_ticket ? "portal-ticket-v1" : "community-no-ticket-v1") + "\n";
#if defined(MAG_RETAIL_V212)
    // An overlay written under the earlier all-owned policy is rebuilt.
    result += "entitlement_policy=retail-v212-installed-packs-v1\n";
#endif
    return result;
}

std::string read_text(const fs::path &path) {
    std::error_code error;
    if (!fs::is_regular_file(fs::symlink_status(path, error))) return {};
    auto bytes = read_all(path, 65536);
    return std::string(bytes.begin(), bytes.end());
}

// The address the last launch gave the game for this server, from its overlay; "" when there is none.
std::string last_address(const std::string &marker, const fs::path &archive, const std::string &server) {
    std::string address, line; bool same_server = false;
    std::istringstream lines(marker);
    while (std::getline(lines, line)) {
        if (line == "server_address=" + server) same_server = true;
        if (line.rfind("server_ipv4=", 0) == 0) address = line.substr(12);
    }
    if (!same_server) return {};
    if (address.empty()) try {
        // An overlay from before the marker named the address: the override in its archive does.
        const auto member = mag::read_psarc_member(decoded_archive(read_all(archive, archive_limit)), settings_member);
        const std::string text(member.begin(), member.end()), key = "MAPSServerAddr = \"";
        if (const auto at = text.rfind(key); at != std::string::npos)
            address = text.substr(at + key.size(), text.find('"', at + key.size()) - at - key.size());
    } catch (const std::exception &) {}
    return can_be_server(server, address) ? address : std::string();
}

// Why a tree from an earlier version cannot be shown to hold only links to the game files and
// its own archive, or "" when it can. Nothing is followed: a symbolic link is itself a refusal.
std::string legacy_view_problem(const fs::path &view, const fs::path &source) {
    std::error_code error;
    if (fs::equivalent(view, source, error) || error) return error ? "the game folder cannot be checked" : "it is the game folder";
    for (auto it = fs::recursive_directory_iterator(view, error); !error && it != fs::recursive_directory_iterator();
         it.increment(error)) {
        const auto relative = it->path().lexically_relative(view);
        const auto status = it->symlink_status(error);
        if (error) break;
        if (fs::is_directory(status)) continue;
        if (!fs::is_regular_file(status)) return relative.generic_string() + " is not an ordinary file";
        if (relative == fs::path(archive_path)) continue;  // the view's own rewritten archive
        // A file with no other name exists only in the view: what the game wrote there (its system
        // cache), or a copy. Removing it touches no other file.
        const auto links = fs::hard_link_count(it->path(), error);
        if (error) break;
        if (links == 1) continue;
        // Otherwise it must be the game's own file at the same place, which keeps its other names.
        const auto original = source / relative;
        if (!fs::is_regular_file(fs::symlink_status(original, error)) || !fs::equivalent(it->path(), original, error) || error)
            return relative.generic_string() + " shares its data with a file other than the game's own at that place";
    }
    return error ? "it cannot be read (" + error.message() + ")" : "";
}
}

std::string mag::remove_legacy_server_view(const fs::path &source_root, const fs::path &owned_root) {
    std::error_code error;
    if (source_root.empty() || owned_root.empty() || !fs::is_directory(fs::symlink_status(owned_root, error))) return {};
    std::vector<fs::path> views;
    for (auto it = fs::directory_iterator(owned_root, error); !error && it != fs::directory_iterator(); it.increment(error)) {
        const auto name = it->path().filename().string();
        if (name == "vfs" || name.rfind(".vfs-", 0) == 0) views.push_back(it->path());
    }
    std::string report;
    const auto source = fs::absolute(source_root, error).lexically_normal();
    for (const auto &view : views) {
        if (!report.empty()) report += " ";
        if (!fs::is_directory(fs::symlink_status(view, error))) {
            report += "Left " + view.string() + " in place: it is not an ordinary folder.";
            continue;
        }
        const auto problem = legacy_view_problem(view, source);
        if (!problem.empty()) {
            report += "Left the old private game view " + view.string() + " in place: " + problem +
                      ". MAG no longer uses it; delete it to free the space.";
            continue;
        }
        // Only folders, links and the view's archive: removing them never touches the game files.
        fs::remove_all(view, error);
        report += error ? "Could not remove the old private game view " + view.string() + " (" + error.message() + ")."
                        : "Removed the old private game view " + view.string() + "; the game files were not touched.";
        error.clear();
    }
    return report;
}

std::string mag::server_override_text(const std::string &host, int tcp_port, int udp_port, bool np_ticket) {
    std::string text = "\n-- MAG player connection override\nMAGClientNetConfig = MAGClientNetConfig or {}\n"
                       "MAGClientNetConfig.EnableNetwork = true\nMAGClientNetConfig.MAPSServerAddr = \"" + host + "\"\n"
                       "MAGClientNetConfig.EnableServerOnClient = false\nMAGClientNetConfig.UseTestClient = false\n"
                       "MAGClientNetConfig.UseNPTicket = " + std::string(np_ticket ? "true" : "false") + "\n";
    if (tcp_port) text += "MAGClientNetConfig.MAPSServerTCPPort = " + std::to_string(tcp_port) + "\n";
    if (udp_port) text += "MAGClientNetConfig.MAPSServerUDPPort = " + std::to_string(udp_port) + "\n";
#if defined(MAG_RETAIL_V212)
    // The retail value: the engine asks about each add-on pack's licence file, so a pack that is
    // not installed is not owned and its mode stays locked (docs/retail-v2.12-branch.md,
    // "Entitlements"). It is written explicitly so the last word is always the retail check.
    text += "MAGClientNetConfig.CheckEntitlements = true\n";
#endif
    return text;
}

std::vector<std::string> mag::look_up_ipv4(const std::string &host) {
    std::vector<std::string> addresses;
#ifdef _WIN32
    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) return addresses;
    struct Cleanup { ~Cleanup() { WSACleanup(); } } cleanup;
#endif
    addrinfo hints{}, *found = nullptr;
    hints.ai_family = AF_INET; hints.ai_socktype = SOCK_STREAM;
    if (getaddrinfo(host.c_str(), nullptr, &hints, &found) != 0) return addresses;
    for (const addrinfo *each = found; each; each = each->ai_next) {
        char text[INET_ADDRSTRLEN] = {};
        if (inet_ntop(AF_INET, &reinterpret_cast<sockaddr_in *>(each->ai_addr)->sin_addr, text, sizeof text)) addresses.push_back(text);
    }
    if (found) freeaddrinfo(found);
    return addresses;
}

mag::OverlayResult mag::create_server_overlay(const fs::path &source_root, const fs::path &owned_root,
                                              const ServerChoice &choice, const std::string &expected_member_sha256,
                                              const ServerLookup &lookup) {
    if (choice.server_address.empty()) return {OverlayStatus::NotNeeded, {}, {}};
    fs::path stage;
    try {
        require(!source_root.empty() && !owned_root.empty(), "The private server overlay location is unavailable.");
        const auto source = fs::absolute(source_root).lexically_normal();
        const auto destination = owned_root / "overlay", marker = owned_root / "server-overlay.txt";
        const auto relative_archive = fs::path(archive_path);
        const auto installed_relative = installed_archive_path ? fs::path(installed_archive_path) : fs::path();
        std::error_code error;
        const auto installed_status = installed_relative.empty() ? fs::file_status(fs::file_type::not_found)
            : fs::symlink_status(source / installed_relative, error);
        require(!error || error == std::errc::no_such_file_or_directory, "The installed game settings could not be checked.");
        const bool installed = fs::exists(installed_status);
        std::vector<uint8_t> installed_raw;
        if (installed) {
            try { installed_raw = read_all(source / installed_relative, archive_limit); }
            catch (const std::exception &failure) { throw ArchiveProblem(failure.what()); }
        }
        const auto wanted = identity(source, choice, expected_member_sha256) +
            "installed_source_sha256=" + (installed ? sha(installed_raw) : "absent") + "\n";
        error.clear();
        fs::create_directories(owned_root, error);
        require(!error && fs::is_directory(fs::symlink_status(owned_root)), "The private server overlay folder could not be created.");
        // Stages a stopped launch left hold only this overlay's own files.
        for (auto it = fs::directory_iterator(owned_root, error); !error && it != fs::directory_iterator(); it.increment(error))
            if (it->path().filename().string().rfind(".overlay-", 0) == 0) { std::error_code ignored; fs::remove_all(it->path(), ignored); }
        error.clear();
        const auto existing = fs::symlink_status(destination, error);
        const auto text = fs::exists(existing) ? read_text(marker) : std::string();
        const auto last = is_ipv4(choice.server_address) ? choice.server_address
                                                         : last_address(text, destination / relative_archive, choice.server_address);
        std::string address = is_ipv4(choice.server_address) || choice.engine_phase ? last : std::string(), note;
        if (address.empty()) {
            const auto found = usable_addresses(lookup, choice.server_address, !last.empty());
            // An address the name still has stays, so a name with several does not rebuild each time.
            address = found.empty() || std::find(found.begin(), found.end(), last) != found.end() ? last : found.front();
            if (found.empty() && !last.empty())
                note = "The name of server " + choice.server_address + " could not be looked up; using its last known address " + last + ".";
            else if (address != last && !last.empty())
                note = "Server " + choice.server_address + " has a new address: " + address + " (was " + last + ").";
        }
        if (fs::exists(existing)) {
            require(fs::is_directory(existing), "The private server overlay is not an ordinary folder.");
            const auto target = destination / relative_archive;
            if (!address.empty() && text.rfind(wanted + "server_ipv4=" + address + "\n", 0) == 0 && fs::is_regular_file(fs::symlink_status(target, error))) {
                std::string manifest = "archive_sha256=" + sha(read_all(target, archive_limit)) + "\n";
                const auto installed_target = destination / installed_relative;
                const bool installed_ready = !installed || fs::is_regular_file(fs::symlink_status(installed_target, error));
                if (installed && installed_ready)
                    manifest += "installed_archive_sha256=" + sha(read_all(installed_target, archive_limit)) + "\n";
                if (installed_ready && text == wanted + "server_ipv4=" + address + "\n" + manifest)
                    return {OverlayStatus::Ready, destination, note};
            }
            // An overlay for other settings, or a changed one: it holds only its own archive, so drop it.
            fs::remove(marker, error);
            fs::remove_all(destination);
        }
        const auto archive_file = source / relative_archive;
        require_archive(fs::is_regular_file(fs::symlink_status(archive_file, error)), "The game settings archive is missing.");
        std::vector<uint8_t> raw;
        try { raw = read_all(archive_file, archive_limit); }
        catch (const std::exception &failure) { throw ArchiveProblem(failure.what()); }
        auto archive = decoded_archive(std::move(raw));
        std::vector<uint8_t> original;
        try { original = mag::read_psarc_member(archive, settings_member); }
        catch (const std::exception &failure) { throw ArchiveProblem(failure.what()); }
        require_archive(sha(original) == expected_member_sha256,
                        "The settings archive does not match the supported retail version. The original was kept.");
        if (address.empty()) throw ServerLookupFailed(choice.server_address);
        const auto override_text = server_override_text(address, choice.tcp_port, choice.udp_port, choice.np_ticket);
        auto replacement = original;
        replacement.insert(replacement.end(), override_text.begin(), override_text.end());
        auto changed = mag::rewrite_psarc_member(archive, settings_member, replacement);
        std::vector<uint8_t> installed_changed;
        if (installed) {
            try { installed_changed = mag::rewrite_psarc_member(decoded_archive(std::move(installed_raw)),
                                                               settings_member, replacement).bytes; }
            catch (const std::exception &failure) { throw ArchiveProblem(std::string("Installed game settings: ") + failure.what()); }
        }

        std::random_device random;
        stage = owned_root / (".overlay-" + std::to_string(random()) + std::to_string(random()));
        require(fs::create_directory(stage), "The private server overlay could not be staged.");
        fs::create_directories(stage / relative_archive.parent_path());
        write_new(stage / relative_archive, std::string(changed.bytes.begin(), changed.bytes.end()));
        std::string manifest = "archive_sha256=" + sha(changed.bytes) + "\n";
        if (installed) {
            fs::create_directories(stage / installed_relative.parent_path());
            write_new(stage / installed_relative, std::string(installed_changed.begin(), installed_changed.end()));
            manifest += "installed_archive_sha256=" + sha(installed_changed) + "\n";
        }
        write_new(marker, wanted + "server_ipv4=" + address + "\n" + manifest);
        fs::rename(stage, destination);
        stage.clear();
        return {OverlayStatus::Ready, destination, note};
    } catch (const ArchiveProblem &failure) {
        if (!stage.empty()) { std::error_code ignored; fs::remove_all(stage, ignored); }
        return {OverlayStatus::ArchiveError, {}, failure.what()};
    } catch (const mag::ServerLookupFailed &failure) {
        return {OverlayStatus::LookupFailed, {}, failure.what()};  // before anything was staged
    } catch (const std::exception &failure) {
        if (!stage.empty()) { std::error_code ignored; fs::remove_all(stage, ignored); }
        return {OverlayStatus::Error, {}, failure.what()};
    }
}
