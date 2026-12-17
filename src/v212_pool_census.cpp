// Lab-only retail 2.12 entity pool census: host thread, safe guest reads and snapshot files.
// Behaviour: docs/v212-pool-census.md. The pure part is v212_pool_census_core.h.
#include "v212_pool_census.h"
#include "v212_pool_census_core.h"
#include "mag_v212_pool_census_profile.h"
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <string>
#include <system_error>
#include <thread>
#if defined(_WIN32)
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#elif defined(__APPLE__)
#include <mach/mach.h>
#include <mach/mach_vm.h>
#else
#include <cerrno>
#include <fcntl.h>
#include <sys/uio.h>
#include <unistd.h>
#endif

extern "C" {
extern uint8_t* vm_base;
extern uint32_t ppu_vm_size;
}

namespace {
namespace fs = std::filesystem;
using namespace mag_v212_census;

constexpr const char* kElfSha256 = "705a6ec6a25458b2401b869e75e2904597304e2c06d9534a171a1dcd54aca2b3";
constexpr unsigned kMaxSnapshots = 256;

// Copies host memory that may be unmapped or protected without faulting.
bool safe_copy(const uint8_t* src, void* dst, size_t n) {
#if defined(_WIN32)
    SIZE_T got = 0;
    return ReadProcessMemory(GetCurrentProcess(), src, dst, n, &got) && got == n;
#elif defined(__APPLE__)
    mach_vm_size_t got = 0;
    return mach_vm_read_overwrite(mach_task_self(), mach_vm_address_t(reinterpret_cast<uintptr_t>(src)),
        mach_vm_size_t(n), mach_vm_address_t(reinterpret_cast<uintptr_t>(dst)), &got) == KERN_SUCCESS && got == n;
#else
    iovec local{dst, n}, remote{const_cast<uint8_t*>(src), n};
    const ssize_t got = process_vm_readv(getpid(), &local, 1, &remote, 1, 0);
    if (got == ssize_t(n)) return true;
    if (got >= 0 || (errno != ENOSYS && errno != EPERM)) return false;
    // Sandboxes may refuse process_vm_readv; the kernel still reports EFAULT for a pipe write
    // from unreadable memory instead of faulting.
    static int pipes[2] = {-1, -1};
    static bool opened = pipe(pipes) == 0 && fcntl(pipes[0], F_SETFL, O_NONBLOCK) == 0 &&
        fcntl(pipes[1], F_SETFL, O_NONBLOCK) == 0;
    if (!opened) return false;
    for (size_t done = 0; done < n;) {
        const size_t chunk = n - done < 4096 ? n - done : 4096;
        if (write(pipes[1], src + done, chunk) != ssize_t(chunk)) return false;
        if (read(pipes[0], static_cast<uint8_t*>(dst) + done, chunk) != ssize_t(chunk)) return false;
        done += chunk;
    }
    return true;
#endif
}

bool guest_read(uint32_t ea, void* dst, uint32_t n) {
    const uint64_t end = ppu_vm_size ? ppu_vm_size : UINT64_C(0x100000000);
    if (!vm_base || !n || ea >= end || n > end - ea) return false;
    return safe_copy(vm_base + ea, dst, n);
}

bool guards_match() {
    for (const auto& g : census_guards) {
        std::vector<uint8_t> bytes(g.length);
        if (!guest_read(g.address, bytes.data(), g.length) || fnv64(bytes.data(), bytes.size()) != g.fnv64) return false;
    }
    return true;
}

struct Config {
    fs::path dir;
    unsigned poll_ms = 500;
    uint32_t raw_bytes = 0;
    std::vector<uint32_t> raw_families, timed;
};

std::string utc_now() {
    const std::time_t now = std::time(nullptr);
    std::tm tm{};
#if defined(_WIN32)
    gmtime_s(&tm, &now);
#else
    gmtime_r(&now, &tm);
#endif
    char s[32];
    std::strftime(s, sizeof s, "%Y-%m-%dT%H:%M:%SZ", &tm);
    return s;
}

bool read_label(const fs::path& dir, std::string& label) {
    std::ifstream in(dir / "census-label.txt", std::ios::binary);
    if (!in) return false;
    char buffer[4096];
    in.read(buffer, sizeof buffer);
    const std::streamsize got = in.gcount();
    label.clear();
    for (std::streamsize i = 0; i < got && buffer[i] != '\n' && buffer[i] != '\r' && label.size() < 200; ++i) {
        const unsigned char c = static_cast<unsigned char>(buffer[i]);
        label += (c < 0x20 || c > 0x7e || c == '"' || c == '\\') ? '_' : char(c);
    }
    return true;
}

bool write_snapshot(const Config& config, unsigned& next_file, const std::string& body, fs::path& written) {
    std::error_code ec;
    for (; next_file < 100000; ++next_file) {
        char name[32];
        std::snprintf(name, sizeof name, "pool-census-%03u.json", next_file);
        written = config.dir / name;
        if (!fs::exists(written, ec)) break;
    }
    fs::path temporary = written;
    temporary += ".tmp";
    {
        std::ofstream out(temporary, std::ios::binary | std::ios::trunc);
        if (!out) return false;
        out.write(body.data(), std::streamsize(body.size()));
        if (!out) return false;
    }
    if (fs::exists(written, ec)) { fs::remove(temporary, ec); return false; }
    fs::rename(temporary, written, ec);
    ++next_file;
    return !ec;
}

void run(Config config) {
    const auto started = std::chrono::steady_clock::now();
    const std::vector<uint32_t> settle(std::begin(census_settle_types), std::end(census_settle_types));
    const Read read = guest_read;
    Settler settler(census_stable_polls);
    unsigned snapshots = 0, next_file = 1;
    std::error_code ec;
    // Timed snapshots due after the latest settled one: (due time, delay in seconds).
    std::vector<std::pair<std::chrono::steady_clock::time_point, uint32_t>> pending;
    while (snapshots < kMaxSnapshots) {
        std::this_thread::sleep_for(std::chrono::milliseconds(config.poll_ms));
        Budget budget(read, UINT64_C(1) << 20);
        const Manager m = read_manager(census_layout, budget, settle, 256);
        uint32_t allocated = 0;
        const uint64_t digest = settle_digest(census_layout, m, &allocated);
        // A map counts as loaded once its objectives exist (docs/v212-pool-census.md, "Polling").
        uint32_t objectives = 0;
        for (const auto& r : m.records_read) if (r.type == census_settle_require_type && r.readable) objectives = r.population;
        const bool loaded = m.ready && m.readable && allocated && objectives;
        const bool settled = settler.step(m.ready && m.readable && objectives, allocated, digest);
        if (!loaded) pending.clear();
        const fs::path request = config.dir / "census-request";
        const bool requested = fs::exists(request, ec);
        const auto now = std::chrono::steady_clock::now();
        uint32_t timed = 0;
        bool due = false;
        if (!settled && !requested)
            for (auto it = pending.begin(); it != pending.end(); ++it)
                if (it->first <= now) { timed = it->second; due = true; pending.erase(it); break; }
        if (!settled && !requested && !due) continue;
        if (requested) fs::remove(request, ec);
        if (settled) {
            pending.clear();
            for (uint32_t delay : config.timed) pending.emplace_back(now + std::chrono::seconds(delay), delay);
        }
        Meta meta;
        meta.trigger = requested ? "request" : settled ? "settled" : "timed";
        meta.offset_ms = timed * 1000u;
        meta.sequence = ++snapshots;
        meta.has_label = read_label(config.dir, meta.label);
        meta.utc = utc_now();
        meta.elf_sha256 = kElfSha256;
        meta.uptime_ms = uint64_t(std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now() - started).count());
        Limits limits;
        limits.raw_bytes = config.raw_bytes;
        limits.raw_families = config.raw_families;
        limits.fields.assign(std::begin(census_fields), std::end(census_fields));
        limits.scan_families.assign(std::begin(census_trigger_families), std::end(census_trigger_families));
        limits.scan_vtables.assign(std::begin(census_trigger_vtables), std::end(census_trigger_vtables));
        limits.scan = census_trigger_scan;
        limits.ref_families.assign(std::begin(census_ref_families), std::end(census_ref_families));
        limits.ref_bytes = census_ref_bytes;
        const std::string body = snapshot(census_layout, read, meta, limits);
        fs::path written;
        const bool ok = write_snapshot(config, next_file, body, written);
        std::fprintf(stderr, "[mag-v212-census] snapshot=%u trigger=%s settle_allocated=%u bytes=%zu %s=%s\n",
            meta.sequence, meta.trigger.c_str(), allocated, body.size(), ok ? "file" : "write_failed",
            written.filename().string().c_str());
        std::fflush(stderr);
    }
    std::fprintf(stderr, "[mag-v212-census] stopped after %u snapshots\n", kMaxSnapshots);
    std::fflush(stderr);
}

int reject(const char* reason) {
    std::fprintf(stderr, "[mag-v212-census] rejected: %s\n", reason);
    std::fflush(stderr);
    return -1;
}

bool parse_unsigned(const char* text, unsigned long& value) {
    if (!text || !*text) return false;
    char* end = nullptr;
    value = std::strtoul(text, &end, 10);
    return end && !*end && text[0] >= '0' && text[0] <= '9';
}
}  // namespace

int mag_v212_pool_census_init() {
    const char* dir = std::getenv("MAG_V212_POOL_CENSUS");
    if (!dir || !*dir) return 0;
    static std::atomic<bool> started{false};
    if (started.load()) return 1;
    Config config;
    std::error_code ec;
    config.dir = fs::absolute(fs::path(dir), ec);
    if (ec || !fs::is_directory(config.dir, ec)) return reject("MAG_V212_POOL_CENSUS is not an existing directory");
    unsigned long value = 0;
    if (const char* poll = std::getenv("MAG_V212_POOL_CENSUS_POLL_MS"); poll && *poll) {
        if (!parse_unsigned(poll, value) || value < 50 || value > 5000) return reject("MAG_V212_POOL_CENSUS_POLL_MS must be 50..5000");
        config.poll_ms = unsigned(value);
    }
    if (const char* raw = std::getenv("MAG_V212_POOL_CENSUS_RAW_BYTES"); raw && *raw) {
        if (!parse_unsigned(raw, value) || value < 32 || value > 1024 || value % 4)
            return reject("MAG_V212_POOL_CENSUS_RAW_BYTES must be a multiple of 4 from 32 to 1024");
        config.raw_bytes = uint32_t(value);
    }
    // A comma-separated list of unsigned numbers within [low, high]; at most `most` entries.
    auto parse_list = [](const char* text, unsigned long low, unsigned long high, size_t most, std::vector<uint32_t>& out) {
        std::string item;
        const std::string all = std::string(text) + ",";
        for (char c : all) {
            if (c != ',') { item += c; continue; }
            unsigned long value = 0;
            if (!parse_unsigned(item.c_str(), value) || value < low || value > high || out.size() >= most) return false;
            out.push_back(uint32_t(value));
            item.clear();
        }
        return !out.empty();
    };
    if (const char* list = std::getenv("MAG_V212_POOL_CENSUS_RAW_FAMILIES"); list && *list) {
        if (!config.raw_bytes) return reject("MAG_V212_POOL_CENSUS_RAW_FAMILIES needs MAG_V212_POOL_CENSUS_RAW_BYTES");
        if (!parse_list(list, 0, 255, 16, config.raw_families))
            return reject("MAG_V212_POOL_CENSUS_RAW_FAMILIES must list up to 16 family numbers 0..255");
    }
    if (const char* list = std::getenv("MAG_V212_POOL_CENSUS_TIMED_S"); list && *list) {
        if (!parse_list(list, 1, 600, 4, config.timed))
            return reject("MAG_V212_POOL_CENSUS_TIMED_S must list up to 4 delays of 1..600 seconds");
    }
    if (!guards_match()) return reject("loaded image does not match the 2.12 pool census profile");
    if (started.exchange(true)) return 1;
    std::fprintf(stderr, "[mag-v212-census] enabled dir=%s poll_ms=%u raw_bytes=%u raw_families=%zu timed=%zu "
        "settle_polls=%u read_only=1\n", config.dir.string().c_str(), config.poll_ms, config.raw_bytes,
        config.raw_families.size(), config.timed.size(), census_stable_polls);
    std::fflush(stderr);
    std::thread(run, config).detach();
    return 1;
}
