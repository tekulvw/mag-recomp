/* Lab capture: job I/O recordings of selected WWS job modules under the runtime's native SPURS
 * job manager (retail 2.12). Off by default; see docs/render-frontend/behavior/material-flush-job-v212.md,
 * "Capture".
 *
 * MAG_JOB_IO_DIR=<directory> and MAG_JOB_IO_MODULES=<ea>[,<ea>...] together enable it (read once,
 * at start). A job whose code lies in a resident streamed region loaded from one of the listed
 * guest addresses is recorded by the runtime's job I/O recorder
 * (runtime/diagnostics/job_io_recorder.h) into <directory>/job-NNNN.jobio: the full v1 format
 * (local store and registers at entry, every transfer and line operation while the job runs,
 * local store and registers when it returns). The recording's tag is the module address. A
 * sidecar <directory>/job-NNNN.services.json lists each job-manager service the job called, in
 * call order, with its argument registers and its result, so a replay can answer the calls
 * (under the native job manager the service window holds no code).
 *
 * MAG_JOB_IO_COUNT=<n> (default 4): recordings per listed module.
 * MAG_JOB_IO_SKIP=<n> (default 0): selected jobs passed over first.
 * MAG_JOB_IO_ARM=<path>: only while this file exists; jobs seen before do not count.
 *
 * It needs the native SPURS policy modules (PS3RECOMP_SPURS_NATIVE_PM), which offer every job entry
 * to the payload hook. The hook takes a selected entry, starts the recorder and enters the job
 * through spurs_native_pm_enter_job itself (the lifted job, exactly as without the hook), then
 * ends the recording. It observes only: no transfer, decision or guest byte changes. Every other
 * entry goes to the hook installed before it (native Edge geometry), unchanged. */
#include "mag_extension.h"
#include "spu_context.h"
#if defined(__has_include)
#if __has_include("spurs_native_pm.h")
#include "spurs_native_pm.h"
#define MAG_JOBIO_WWS_NATIVE_PM 1
#endif
#endif
#include "diagnostics/job_io_recorder.h"

#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <string>
#include <utility>
#include <vector>

#if MAG_JOBIO_WWS_NATIVE_PM
extern "C" void spu_halt(spu_context*);

namespace {

constexpr unsigned kMaxModules = 16;
constexpr int kExitUnsupported = 86;

struct Config {
    bool on = false;
    std::string dir, arm;
    std::vector<uint32_t> modules;
    unsigned count = 4;
    unsigned long long skip = 0;
};

Config read_config() {
    Config c;
    const char* dir = std::getenv("MAG_JOB_IO_DIR");
    const char* list = std::getenv("MAG_JOB_IO_MODULES");
    if (!dir || !*dir || !list || !*list) return c;
    for (const char* p = list; *p;) {
        while (*p == ',' || *p == ' ' || *p == ';') ++p;
        if (!*p) break;
        char* end = nullptr;
        const unsigned long long v = std::strtoull(p, &end, 0);
        if (end == p || !v || v > 0xFFFFFFFFull || c.modules.size() == kMaxModules) {
            std::fprintf(stderr, "[jobio-wws] MAG_JOB_IO_MODULES: entry not understood at '%s'; recording off\n", p);
            return Config{};
        }
        c.modules.push_back(static_cast<uint32_t>(v));
        p = end;
    }
    if (c.modules.empty()) return c;
    c.dir = dir;
    if (const char* e = std::getenv("MAG_JOB_IO_COUNT"); e && *e) c.count = static_cast<unsigned>(std::strtoul(e, nullptr, 10));
    if (const char* e = std::getenv("MAG_JOB_IO_SKIP"); e && *e) c.skip = std::strtoull(e, nullptr, 10);
    if (const char* e = std::getenv("MAG_JOB_IO_ARM"); e && *e) c.arm = e;
    c.on = c.count > 0;
    return c;
}

const Config config = read_config();
std::mutex lock;                        // selection counters and file numbering
unsigned long long seen = 0;            // selected jobs seen while armed
unsigned taken[kMaxModules] = {};       // recordings started per module
unsigned written = 0;                   // the recorder's next file number (it numbers its own writes)
unsigned done_modules = 0;
spurs_native_pm_payload_fn previous = nullptr;
thread_local bool inside = false;       // the hook's own nested enter_job

/* Service log of the recorded job on this thread. */
struct ServiceCall { unsigned slot; uint32_t in[4][4]; uint32_t out[4]; int rc; };
thread_local std::vector<ServiceCall>* calls = nullptr;
thread_local const spurs_native_services* original = nullptr;
thread_local spurs_native_services wrapped{};

template <unsigned I>
int logged_service(spu_context* c) {
    ServiceCall s{};
    s.slot = I;
    for (unsigned r = 0; r < 4; ++r)
        for (unsigned w = 0; w < 4; ++w) s.in[r][w] = c->gpr[3 + r]._u32[w];
    s.rc = original->slot[I](c);
    for (unsigned w = 0; w < 4; ++w) s.out[w] = c->gpr[3]._u32[w];
    if (calls) calls->push_back(s);
    return s.rc;
}
template <unsigned... I>
constexpr spurs_native_service_fn logger_for(unsigned slot, std::integer_sequence<unsigned, I...>) {
    spurs_native_service_fn table[] = {logged_service<I>...};
    return table[slot];
}
spurs_native_service_fn logger(unsigned slot) {
    return logger_for(slot, std::make_integer_sequence<unsigned, SPURS_NATIVE_PM_SLOTS>{});
}

/* The listed module whose resident region holds `entry`, or -1. */
std::atomic<unsigned> outside_reports{0};
int module_of(const spu_context* c, uint32_t entry, uint32_t* ea) {
    for (const auto& m : c->resident_code) {
        if (!m.image_id || !m.size) continue;
        for (std::size_t i = 0; i < config.modules.size(); ++i) {
            if (config.modules[i] != m.source_ea) continue;
            if (entry >= m.lsa && entry - m.lsa < m.size) { *ea = m.source_ea; return static_cast<int>(i); }
            /* A listed module is resident but the entry lies outside its registered span: say so
             * (a few times), since such jobs are never recorded. */
            if (outside_reports.fetch_add(1, std::memory_order_relaxed) < 4)
                std::fprintf(stderr, "[jobio-wws] entry 0x%05X is outside listed module 0x%08X's resident span "
                                     "[0x%05X, +0x%X); not recorded\n", entry, m.source_ea, m.lsa, m.size);
        }
    }
    return -1;
}

bool armed() {
    if (config.arm.empty()) return true;
    std::FILE* f = std::fopen(config.arm.c_str(), "rb");
    if (!f) return false;
    std::fclose(f);
    return true;
}

/* Writes the sidecar of recording `index`, after checking that the recorder wrote that file for
 * this job (its header's tag and entry). */
void write_sidecar(unsigned index, uint32_t module, uint32_t entry, const std::vector<ServiceCall>& log) {
    char name[64];
    std::snprintf(name, sizeof name, "/job-%04u.jobio", index);
    const std::string recording = config.dir + name;
    uint32_t head[8] = {};
    bool matches = false;
    if (std::FILE* f = std::fopen(recording.c_str(), "rb")) {
        matches = std::fread(head, sizeof head, 1, f) == 1 && head[0] == 0x4A4F4249u && head[2] == module &&
                  (head[3] & 0x3FFFFu) == entry;
        std::fclose(f);
    }
    if (!matches) {
        std::fprintf(stderr, "[jobio-wws] %s is not this job's recording (another recorder user?); no sidecar\n",
                     recording.c_str());
        return;
    }
    std::snprintf(name, sizeof name, "/job-%04u.services.json", index);
    const std::string path = config.dir + name, temporary = path + ".tmp";
    std::FILE* f = std::fopen(temporary.c_str(), "wb");
    if (!f) return;
    bool ok = std::fprintf(f, "{\"schema\":1,\"recording\":\"job-%04u.jobio\",\"module_ea\":%u,\"entry\":%u,"
                              "\"format_version\":%u,\"truncated\":%u,\"services\":[",
                           index, module, entry, head[1], head[6]) > 0;
    for (std::size_t i = 0; i < log.size(); ++i) {
        const auto& s = log[i];
        ok = ok && std::fprintf(f, "%s{\"slot\":%u,\"rc\":%d,\"in\":[", i ? "," : "", s.slot, s.rc) > 0;
        for (unsigned r = 0; r < 4; ++r)
            ok = ok && std::fprintf(f, "%s[%u,%u,%u,%u]", r ? "," : "", s.in[r][0], s.in[r][1], s.in[r][2], s.in[r][3]) > 0;
        ok = ok && std::fprintf(f, "],\"r3_out\":[%u,%u,%u,%u]}", s.out[0], s.out[1], s.out[2], s.out[3]) > 0;
    }
    ok = ok && std::fprintf(f, "]}\n") > 0;
    if (std::fclose(f) != 0 || !ok || std::rename(temporary.c_str(), path.c_str()) != 0) std::remove(temporary.c_str());
}

int hook(spu_context* c, uint32_t entry) {
    if (inside) return 0;    // the nested entry below: run the job as code
    uint32_t module = 0;
    const int which = module_of(c, entry, &module);
    bool take = false;
    if (which >= 0) {
        std::lock_guard<std::mutex> guard(lock);
        if (taken[which] < config.count && armed() && seen++ >= config.skip &&
            !__atomic_load_n(&ps3_jobio_active, __ATOMIC_ACQUIRE))
            take = true;
    }
    if (!take) return previous ? previous(c, entry) : 0;

    /* The recording's entry pc is the job's (the nested entry sets it again). */
    c->pc = entry;
    if (ps3_jobio_begin(c, module, config.dir.c_str()) != 0) return previous ? previous(c, entry) : 0;
    {
        std::lock_guard<std::mutex> guard(lock);
        ++taken[which];
    }
    std::vector<ServiceCall> log;
    calls = &log;
    original = c->native_services;
    if (original) {
        for (unsigned i = 0; i < SPURS_NATIVE_PM_SLOTS; ++i) wrapped.slot[i] = original->slot[i] ? logger(i) : nullptr;
        c->native_services = &wrapped;
    }
    /* Entered exactly as spurs_native_pm_enter_job set it up for this hook. */
    inside = true;
    const int rc = spurs_native_pm_enter_job(c, entry, c->gpr[1]._u32[0], c->gpr[1]._u32[1], c->gpr[3]._u32[0],
                                             c->gpr[4]._u32[0]);
    inside = false;
    if (original) c->native_services = original;
    calls = nullptr;
    original = nullptr;
    const int ended = ps3_jobio_end(c);
    unsigned index = 0, finished = 0;
    {
        std::lock_guard<std::mutex> guard(lock);
        if (ended == 0) index = written++;
        if (taken[which] == config.count) finished = ++done_modules;
    }
    if (ended == 0) write_sidecar(index, module, entry, log);
    else std::fprintf(stderr, "[jobio-wws] recording of module 0x%08X could not be written\n", module);
    if (finished == config.modules.size())
        std::fprintf(stderr, "[jobio-wws] done: %u recordings of each listed module\n", config.count);
    if (rc == SPURS_NATIVE_PM_JOB_HALTED) spu_halt(c);    // as the job manager passes a halt on
    if (rc != 0) {
        std::fprintf(stderr, "[jobio-wws] job at 0x%05X of module 0x%08X came back at 0x%05X; stopping\n", entry, module,
                     static_cast<unsigned>(c->pc & 0x3FFFFu));
        std::fflush(stderr);
        std::_Exit(kExitUnsupported);
    }
    return 1;
}

void on_start(const char*) {
    const char* npm = std::getenv("PS3RECOMP_SPURS_NATIVE_PM");
    if (!npm || !*npm || !std::strcmp(npm, "0")) {
        std::fprintf(stderr, "[jobio-wws] MAG_JOB_IO_MODULES needs the native SPURS policy modules "
                             "(PS3RECOMP_SPURS_NATIVE_PM); nothing is recorded\n");
        return;
    }
    previous = spurs_native_pm_payload_hook();
    spurs_native_pm_set_payload_hook(hook);
    std::fprintf(stderr, "[jobio-wws] recording %u job(s) of each of %zu module(s) into %s (skip %llu%s)\n",
                 config.count, config.modules.size(), config.dir.c_str(), config.skip,
                 config.arm.empty() ? "" : ", while the arm file exists");
}

struct Register {
    Register() {
        if (!config.on) return;
        MagExtensionCallbacks callbacks{};
        callbacks.start = on_start;
        if (mag_extension_register(&callbacks) != 0)
            std::fprintf(stderr, "[jobio-wws] could not register; nothing is recorded\n");
    }
} registration;

}  // namespace
#endif
