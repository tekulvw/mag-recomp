/* Native Edge geometry child job: the engine shim. Registers a payload override
 * (src/mag_extension.h) that runs the job natively when MAG_NATIVE_EDGEGEOM=1, following the
 * integration contract and job API calling contract of
 * docs/render-frontend/behavior/edge-geometry-job.md. Every guest-memory effect goes through
 * the runtime's MFC channel interface (spu_wrch/spu_rdch) on tag 31, and every job-manager
 * service is called as the lifted job's own calls are (service()). MAG_NATIVE_EDGEGEOM_STATS=1 adds
 * handled/refused counters per kind and reason, printed every few seconds and at exit. */
#ifdef _WIN32
#ifndef NOMINMAX
#define NOMINMAX
#endif
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>
#endif
#include "edgegeom.h"
#include "edgegeom_wait.h"
#include "mag_extension.h"
#include "mag_session_monitor.h"
#include "player_sign_in_refusal.h"
#include "spu_context.h"
#include "spu_coherency.h"
/* spu_lifted_lookup: the dispatcher's own resolver. For a resident verified streamed region it
 * compares the region's code once per load and returns NULL while it does not match. */
#include "spu_interp.h"
/* A runtime with native SPURS policy modules (spurs_native_pm.h, PS3RECOMP_SPURS_NATIVE_PM) enters
 * jobs from host code instead of the lifted policy's payload call. Older runtimes lack the header. */
#if defined(__has_include)
#if __has_include("spurs_native_pm.h")
#include "spurs_native_pm.h"
#define MAG_EDGEGEOM_NATIVE_PM 1
#endif
#endif

#include <algorithm>
#include <atomic>
#include <charconv>
#include <chrono>
#include <condition_variable>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <optional>
#include <thread>

/* The runtime's channel interface (runtime/spu/spu_channels.c), declared as the interpreter does. */
#if defined(__clang__)
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wreturn-type-c-linkage"
#elif defined(_MSC_VER)
#pragma warning(push)
#pragma warning(disable : 4190)
#endif
extern "C" {
void spu_wrch(spu_context* ctx, uint32_t channel, u128 value);
u128 spu_rdch(spu_context* ctx, uint32_t channel);

}
#if defined(__clang__)
#pragma clang diagnostic pop
#elif defined(_MSC_VER)
#pragma warning(pop)
#endif

#ifdef MAG_EDGEGEOM_TEST_CLOCK
extern thread_local uint64_t mag_edgegeom_test_ns;
extern void mag_edgegeom_test_park(uint64_t ns, bool pending);
extern void mag_edgegeom_test_before_park(std::mutex&, uint64_t& ns);
extern void mag_edgegeom_test_after_park(bool notified);
#endif

#ifdef MAG_EDGEGEOM_BENCH
extern bool mag_edgegeom_bench_pause(uint64_t elapsed_ns);
#endif

namespace {
using namespace mag_edgegeom;

/* Identity (section "Identity"). Retail 2.12 carries a rebuilt module at another guest address,
 * with another entry and image size and the same behaviour contract
 * (docs/render-frontend/behavior/edge-geometry-job-v212.md); a build serves one target. */
#if defined(MAG_RETAIL_V212)
constexpr uint32_t kEntry = 0x15370, kModuleEa = 0x013C1880, kModuleLs = 0x4000, kModuleImage = 0x1B1F0;
#else
constexpr uint32_t kEntry = 0x15898, kModuleEa = 0x01963A00, kModuleLs = 0x4000, kModuleImage = 0x1B870;
#endif
/* Runtime residency state of a verified streamed region (runtime/spu/spu_channels.c). */
constexpr int kResidencyVerified = 2;
/* Job API context fields and service slots ("Job API calling contract"). */
constexpr uint32_t kCtxSpu = 0x00, kCtxUserdata = 0x20, kSlotGetBuffer = 0x34, kSlotFinish = 0x44, kSlotRelease = 0x48;
constexpr uint32_t kTag = 31;
constexpr uint32_t kFrame = 512;
constexpr uint32_t kMaxDma = 16384;
constexpr uint32_t kMaxHole = 255u * 16u;   /* configuration byte 1 is the size in 16-byte units */

const bool enabled = [] { const char* e = std::getenv("MAG_NATIVE_EDGEGEOM"); return e && !std::strcmp(e, "1"); }();
/* Zero disables the diagnostic. "1" includes empty draws. "wind:N" samples only
 * group 3 with produced vertices and a draw, across all workers. */
struct ForceRefuse { bool all; unsigned wind_interval; };
const ForceRefuse force_refuse = []() -> ForceRefuse {
    const char* e = std::getenv("MAG_NATIVE_EDGEGEOM_FORCE_REFUSE");
    if (!e) return {};
    if (!std::strcmp(e, "1")) return {true, 0};
    if (std::strncmp(e, "wind:", 5)) return {};
    const char* end = e + std::strlen(e);
    unsigned interval = 0;
    const auto parsed = std::from_chars(e + 5, end, interval);
    return {false, parsed.ec == std::errc{} && parsed.ptr == end ? interval : 0};
}();
std::atomic<uint64_t> wind_draws{0};
const bool stats = [] { const char* e = std::getenv("MAG_NATIVE_EDGEGEOM_STATS"); return e && !std::strcmp(e, "1"); }();
enum class Stop { running, host, stalled };
std::atomic<Stop> stop{Stop::running};
std::atomic<uint64_t> graphics_polls{0};
bool stopping() { return stop.load(std::memory_order_relaxed) != Stop::running; }
const uint64_t ring_budget_ns = []() -> uint64_t {
    const char* e = std::getenv("MAG_NATIVE_EDGEGEOM_RING_WAIT");
    /* A sleeping worker could hold the optional runtime lockstep token. */
    const char* lockstep = std::getenv("SPU_LOCKSTEP");
    if (lockstep && *lockstep && *lockstep != '0') return 0;
    return e ? RingWait::budget(e) : RingWait::unlimited;
}();

const RingPolicy policy = [] {
    const char* e = std::getenv("MAG_NATIVE_EDGEGEOM_RING_POLICY");
    return ring_policy(e ? e : "");
}();

const unsigned ring_log_limit = [] {
    const char* e = std::getenv("MAG_NATIVE_EDGEGEOM_RING_LOG_LIMIT");
    if (!e) return 200u;
    const char* end = e + std::strlen(e);
    unsigned limit = 0;
    const auto parsed = std::from_chars(e, end, limit);
    return parsed.ec == std::errc{} && parsed.ptr == end ? limit : 200u;
}();

/* Diagnostic counters: [kind][reason]; kind none for refusals decided before the kind. */
std::atomic<uint64_t> counters[kKindCount][kReasonCount];
std::atomic<uint64_t> handled_ns{0};
RingWaitTimes ring_recovered[kKindCount], ring_refused[kKindCount];
std::atomic<int64_t> last_report_ms{0};
std::atomic<uint64_t> spare_nonempty{0}, spare_draws{0}, ring_omitted{0};
std::atomic<uint64_t> waits_over_2s{0}, wait_warnings{0}, losses_64{0};

/* Report sizes and flags only. The original may have incremented its refused
 * byte counter without configuring a single byte of spare storage. */
void observe_spare(const RingRecord& r, const uint8_t* bytes, uint32_t request, uint32_t capacity) {
    /* One first observation across workers, plus one warning if a spare
     * appears later. A configured first observation sets both bits. */
    static std::atomic<unsigned> seen{0};
    const bool configured = r.start || r.end || r.top;
    if (configured) spare_nonempty.fetch_add(1, std::memory_order_relaxed);
    const unsigned flags = configured ? 3u : 1u;
    if ((seen.fetch_or(flags, std::memory_order_relaxed) & flags) == flags) return;
    const bool zero = std::all_of(bytes, bytes + 128, [](uint8_t b) { return b == 0; });
    std::fprintf(stderr, "[native-edgegeom] %sspare_configured=%u record_zero=%u capacity_bytes=%u "
                 "remaining_bytes=%u ring_bytes=%u request_bytes=%u\n",
                 configured ? "WARNING unexpected " : "", unsigned(configured), unsigned(zero),
                 r.end >= r.start ? r.end - r.start : 0,
                 r.top >= r.start && r.top <= r.end ? r.end - r.top : 0, capacity, request);
}

void count(Kind kind, Reason reason, uint64_t ns) {
    if (!stats) return;
    counters[kind][reason].fetch_add(1, std::memory_order_relaxed);
    if (reason == kHandled) handled_ns.fetch_add(ns, std::memory_order_relaxed);
}

void report_wait(Kind kind, const char* outcome, const RingWaitTimes& times) {
    uint64_t count = 0;
    unsigned long long bins[RingWaitTimes::bin_count];
    for (unsigned i = 0; i < RingWaitTimes::bin_count; ++i) {
        bins[i] = times.bins[i].load(std::memory_order_relaxed);
        count += bins[i];
    }
    if (!count) return;
    std::fprintf(stderr, "[native-edgegeom]   kind=%s ring_%s=%llu\n", kind_name(kind), outcome,
                 (unsigned long long)count);
    const auto probes = times.probes.load(std::memory_order_relaxed);
    static_assert(RingWaitTimes::bin_count == 8);
    std::fprintf(stderr, "[native-edgegeom]   kind=%s ring_wait=%s max_us=%llu bins=%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu over_34ms=%llu "
                 "total_us=%llu probes=%llu probes_per_wait=%.2f\n",
                 kind_name(kind), outcome, (unsigned long long)times.max_us.load(std::memory_order_relaxed),
                 bins[0], bins[1], bins[2], bins[3], bins[4], bins[5], bins[6], bins[7],
                 (unsigned long long)times.over_34ms.load(std::memory_order_relaxed),
                 (unsigned long long)(times.total_ns.load(std::memory_order_relaxed) / 1000),
                 (unsigned long long)probes, double(probes) / double(count));
}

void report(const char* when) {
    uint64_t total = 0, handled = 0;
    for (auto& row : counters) for (unsigned r = 0; r < kReasonCount; ++r) {
        const uint64_t n = row[r].load(std::memory_order_relaxed);
        total += n; if (r == kHandled) handled += n;
    }
    std::fprintf(stderr, "[native-edgegeom] %s: invocations=%llu handled=%llu refused=%llu mean_native_us=%.2f\n", when,
                 (unsigned long long)total, (unsigned long long)handled, (unsigned long long)(total - handled),
                 handled ? handled_ns.load() / 1000.0 / double(handled) : 0.0);
    std::fprintf(stderr, "[native-edgegeom]   spare_nonempty=%llu spare_draws=%llu ring_omitted=%llu "
                 "losses_64=%llu waits_over_2s=%llu wait_warnings=%llu\n",
                 (unsigned long long)spare_nonempty.load(), (unsigned long long)spare_draws.load(),
                 (unsigned long long)ring_omitted.load(), (unsigned long long)losses_64.load(),
                 (unsigned long long)waits_over_2s.load(), (unsigned long long)wait_warnings.load());
    for (unsigned k = 0; k < kKindCount; ++k)
        for (unsigned r = 0; r < kReasonCount; ++r) {
            const uint64_t n = counters[k][r].load(std::memory_order_relaxed);
            if (n) std::fprintf(stderr, "[native-edgegeom]   kind=%s %s=%llu\n", kind_name(Kind(k)), reason_name(Reason(r)),
                                (unsigned long long)n);
        }
    for (unsigned k = 0; k < kKindCount; ++k) {
        report_wait(Kind(k), "recovered", ring_recovered[k]);
        report_wait(Kind(k), "refused", ring_refused[k]);
    }
    std::fflush(stderr);
}

/* One cap per reason. Long recoveries have their own allowance. The view and
 * hole identify where to correlate a parent trace, not a verified pass name. */
void log_event(Reason reason, Kind kind, const Inputs* in = nullptr,
               uint32_t ring = 0, uint64_t ns = 0, const LabelProgress& progress = {}, bool ongoing = false,
               uint64_t still_ns = 0) {
    static std::atomic<uint64_t> shown[kReasonCount]{};
    if (!ongoing && !still_ns && shown[reason].fetch_add(1, std::memory_order_relaxed) >= ring_log_limit) return;
    const auto utc_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::system_clock::now().time_since_epoch()).count();
    char group[8] = "unknown";
    uint32_t view = 0, hole = 0;
    if (in) {
        std::snprintf(group, sizeof group, "%u", unsigned(in->userdata[0xA7]));
        if (in->slot[17].size >= 128) view = in->slot[17].address;
        const auto* h = in->userdata + 0x98;
        hole = uint32_t(h[0]) << 24 | uint32_t(h[1]) << 16 | uint32_t(h[2]) << 8 | h[3];
    }
    const char* event = ongoing ? "waiting" : reason == kHandled ? "recovered" : "refused";
    const char* detail = reason == kHandled ? "ring" : reason_name(reason);
    char duration[48]{};
    if (still_ns) std::snprintf(duration, sizeof duration, " still_us=%llu", (unsigned long long)(still_ns / 1000));
    std::fprintf(stderr, "[native-edgegeom] utc_ms=%lld %s=%s group=%s kind=%s pass=unknown "
                 "view=0x%08X hole=0x%08X ring=0x%08X label=0x%08X wait_us=%llu consumer_moved=%s%s\n",
                 (long long)utc_ms, still_ns ? "fatal" : event, still_ns ? "ring_stalled" : detail, group, kind_name(kind),
                 view, hole, ring, still_ns ? progress.latest_address : progress.address,
                 (unsigned long long)(ns / 1000), progress.result(), duration);
}

void early_refusal(Reason reason) {
    if (stats) log_event(reason, kKindNone);
    count(kKindNone, reason, 0);
}

uint64_t clock_ns() {
#ifdef MAG_EDGEGEOM_TEST_CLOCK
    if (mag_edgegeom_test_ns) return mag_edgegeom_test_ns;
#endif
    return uint64_t(std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count());
}

/* One private signal per blocked job. The SDK invokes wake inside coherence
 * and synchronizes removal with any callback in flight. Never enter the SDK
 * with the signal mutex held. wait_for releases it while parked. Guest
 * exit can run static destructors with workers live, so use only job-local
 * synchronization. The bounded timeout also covers host stop. */
struct LabelWatch {
    spu_coh_watch watch{};
    std::mutex mutex;
    std::condition_variable cv;
    bool pending = false;

    static void wake(void* opaque) {
        auto& w = *static_cast<LabelWatch*>(opaque);
        std::lock_guard lock(w.mutex);
        if (!w.pending) {
            w.pending = true;
            w.cv.notify_one();
        }
    }
    explicit LabelWatch(uint32_t label) {
        spu_lockline_lock();
        spu_coh_watch_add(&watch, label, wake, this);
        spu_lockline_unlock();
    }
    ~LabelWatch() {
        spu_lockline_lock();
        spu_coh_watch_remove(&watch);
        spu_lockline_unlock();
    }
    void park(uint64_t ns) {
        std::unique_lock lock(mutex);
#ifdef MAG_EDGEGEOM_TEST_CLOCK
        if (mag_edgegeom_test_ns) {
            mag_edgegeom_test_park(ns, pending);
            pending = false;
            return;
        }
        mag_edgegeom_test_before_park(mutex, ns);
#endif
        cv.wait_for(lock, std::chrono::nanoseconds(ns), [this] { return pending; });
#ifdef MAG_EDGEGEOM_TEST_CLOCK
        mag_edgegeom_test_after_park(pending);
#endif
        pending = false;
    }
};

struct JobWait : RingWait {
    std::optional<LabelWatch> label_watch;
};

/* False identifies the Windows Sleep(1) fallback for timer calibration. */
bool ring_sleep(uint64_t ns) {
#ifdef _WIN32
    /* As in the runtime's audio pacing, use a relative high-resolution timer.
     * Each worker needs its own one-shot so peers cannot reset its wakeup. */
    constexpr DWORD high_resolution = 0x00000002;  /* CREATE_WAITABLE_TIMER_HIGH_RESOLUTION */
    struct Timer {
        HANDLE handle = CreateWaitableTimerExW(nullptr, nullptr, high_resolution, TIMER_MODIFY_STATE | SYNCHRONIZE);
        ~Timer() { if (handle) CloseHandle(handle); }
    };
    static thread_local Timer timer;
    LARGE_INTEGER due;
    due.QuadPart = -static_cast<LONGLONG>((ns + 99) / 100);
    if (timer.handle && SetWaitableTimer(timer.handle, &due, 0, nullptr, nullptr, FALSE)) {
        /* A timeout also returns to the probe. Never wait indefinitely on a timer. */
        const DWORD result = WaitForSingleObject(timer.handle, 1);
        if (result == WAIT_OBJECT_0 || result == WAIT_TIMEOUT) return true;
    }
    Sleep(1);
    return false;
#else
    std::this_thread::sleep_for(std::chrono::nanoseconds(ns));
    return true;
#endif
}

/* Called only after a blocked probe or sustained reservation contention.
 * Warnings must work even without stats and after the ordinary log cap. */
bool retry_ring(JobWait& wait, Kind kind, const Inputs& in, uint32_t line, const LabelProgress& progress,
                bool full) {
    if (!ring_budget_ns || stopping()) return false;
    uint64_t ns;
    const uint64_t now = clock_ns();
    // A failed conditional store need not involve a consumer label.
    const auto mode = !full && policy == RingPolicy::watch ? RingPolicy::legacy : policy;
    if (!wait.next_pause(now, ns, ring_budget_ns, mode)) return false;
    if (full && ring_budget_ns == RingWait::unlimited &&
        wait.stall.blocked(now, graphics_polls.load(std::memory_order_relaxed), mag_session_loading(),
                           progress.latest_address, progress.latest)) {
        // The host and all workers compete for the same transition. No teardown
        // against live guest threads. Use the SDK's fatal SPU status and the
        // same one-shot supervisor notice as the level check.
        Stop expected = Stop::running;
        if (!stop.compare_exchange_strong(expected, Stop::stalled)) return false;
        log_event(kHandled, kind, &in, line, now - wait.start_ns, progress, false, wait.stall.still_ns);
        std::fflush(stderr);
        if (const char* owned = std::getenv("MAG_PLAYER_OVERLAY_ROOT"); owned && *owned)
            mag::leave_game_notice(owned, "MAG stopped because a graphics buffer made no progress for 30 seconds. "
                                          "Restart MAG. If this happens again, include engine.log in your report.");
#ifdef SPURS_NATIVE_PM_FATAL_EXIT
        std::_Exit(SPURS_NATIVE_PM_FATAL_EXIT);
#else
        std::_Exit(86);  // SDKs before the native policy module header
#endif
    }
    const bool first = wait.next_warning_ns == RingWait::first_warning_ns;
    if (wait.warning_due(now)) {
        if (first) waits_over_2s.fetch_add(1, std::memory_order_relaxed);
        wait_warnings.fetch_add(1, std::memory_order_relaxed);
        log_event(kHandled, kind, &in, line, now - wait.start_ns, progress, true);
    }
#ifdef MAG_EDGEGEOM_BENCH
    if (mag_edgegeom_bench_pause(now - wait.start_ns)) return true;
#endif
    if (mode == RingPolicy::poll) return true;
    if (mode == RingPolicy::watch && !wait.noisy(now)) {
        auto& signal = wait.label_watch;
        if (!signal || signal->watch.line != (progress.latest_address & ~127u)) {
            signal.emplace(progress.latest_address);
            return true;  // recheck after arming, even if the store preceded registration
        }
        signal->park(ns);
        return true;
    }
    wait.label_watch.reset();
    if (mode == RingPolicy::watch) ns = std::min<uint64_t>(50'000, ns);
#ifdef MAG_EDGEGEOM_TEST_CLOCK
    if (mag_edgegeom_test_ns) return true;
#endif
    if (!ns) {
        std::this_thread::yield();
        return true;
    }
    ring_sleep(ns);
    return true;
}

void on_frame() {
    graphics_polls.fetch_add(1, std::memory_order_relaxed);
    if (!stats) return;
    const int64_t now = int64_t(clock_ns() / 1000000u);
    int64_t last = last_report_ms.load(std::memory_order_relaxed);
    if (!last) { last_report_ms.store(now); return; }
    if (now - last >= 5000 && last_report_ms.compare_exchange_strong(last, now)) report("periodic");
}

void on_stop() {
    Stop expected = Stop::running;
    if (!stop.compare_exchange_strong(expected, Stop::host)) return;
    if (stats) report("exit");
}

inline uint32_t ls32(const spu_context* c, uint32_t a) {
    const uint8_t* p = c->ls + (a & SPU_LS_MASK);
    return uint32_t(p[0]) << 24 | uint32_t(p[1]) << 16 | uint32_t(p[2]) << 8 | p[3];
}
inline u128 splat(uint32_t v) { u128 r; for (auto& w : r._u32) w = v; return r; }
inline void wr(spu_context* c, uint32_t ch, uint32_t v) { spu_wrch(c, ch, spu_make_preferred_u32(v)); }

/* One MFC command on tag 31; the runtime completes ordinary transfers synchronously, and the
 * tag wait keeps that explicit. */
void mfc(spu_context* c, uint32_t cmd, uint32_t lsa, uint32_t ea, uint32_t size) {
    wr(c, MFC_LSA, lsa); wr(c, MFC_EAH, 0); wr(c, MFC_EAL, ea); wr(c, MFC_Size, size); wr(c, MFC_TagID, kTag);
    wr(c, MFC_Cmd, cmd);
}
void wait_tag(spu_context* c) {
    wr(c, MFC_WrTagMask, 1u << kTag); wr(c, MFC_WrTagUpdate, 2);
    (void)spu_rdch(c, MFC_RdTagStat);
}

/* MAG_NATIVE_EDGEGEOM_TRACE=N: print the first N job-manager service calls (diagnostic). */
const unsigned trace_limit = [] { const char* e = std::getenv("MAG_NATIVE_EDGEGEOM_TRACE"); return e ? unsigned(std::strtoul(e, nullptr, 10)) : 0u; }();
std::atomic<unsigned> traced{0};

/* Calls a job-manager service as an SPU subroutine, exactly as a lifted job's `bisl` does: link
 * in r0, a nested host frame (host_depth), the runtime's dispatch and drain up to the link, and
 * the image restored afterwards. Interrupts are disabled around the call and re-enabled after,
 * as the job does. This works in whatever context state the lifted job itself would run in; the
 * runtime's spu_native_service_call scope also requires a RUNNING status that SPURS policy
 * contexts do not carry, and refused every call in game. Returns 0 when the service returned to
 * the link with the stack pointer intact, -1 otherwise. */
int service(spu_context* c, uint32_t context, uint32_t slot, uint32_t a3, uint32_t a4, uint32_t a5, uint32_t a6,
            bool with_a6) {
    const uint32_t entry = ls32(c, context + slot) & SPU_LS_MASK & ~3u;
    c->gpr[3] = splat(a3); c->gpr[4] = splat(a4); c->gpr[5] = splat(a5);
    if (with_a6) c->gpr[6] = splat(a6);
    const uint32_t stack = c->gpr[1]._u32[0];
    const bool trace = trace_limit && traced.fetch_add(1, std::memory_order_relaxed) < trace_limit;
    if (trace)
        std::fprintf(stderr, "[native-edgegeom] service slot=+0x%02X entry=0x%05X args=%u,%u,%u,%u status=0x%X ie=%u "
                     "irq_saved=%d irq_frame=%d pending=%d depth=%u policy=%d image=%d sp=0x%05X\n",
                     slot, entry, a3, a4, a5, with_a6 ? a6 : 0, c->status, c->int_enable, c->irq_saved,
                     c->irq_frame != nullptr, g_spu_trampoline_fn != nullptr, c->host_depth, c->policy_mode, c->image_id, stack);
    c->int_enable = 0;
    c->gpr[0] = spu_make_preferred_u32(kEntry);
    const int32_t image = c->image_id;
    c->pc = entry;
    c->host_depth++;
    spu_indirect_branch(c);
    spu_drain_call(c, kEntry);
    c->host_depth--;
    spu_img_restore(c, image);
    c->int_enable = 1;
    const int result = (c->pc & SPU_LS_MASK) == kEntry && c->gpr[1]._u32[0] == stack ? 0 : -1;
    if (trace)
        std::fprintf(stderr, "[native-edgegeom] service slot=+0x%02X -> %d pc=0x%05X r3=%08X %08X %08X %08X sp=0x%05X\n", slot,
                     result, c->pc, c->gpr[3]._u32[0], c->gpr[3]._u32[1], c->gpr[3]._u32[2], c->gpr[3]._u32[3], c->gpr[1]._u32[0]);
    return result;
}

/* A service that does not return to its link, or returns with another stack pointer, has
 * already changed job-manager state: neither a refusal nor a continuation is safe. Stop visibly. */
[[noreturn]] void service_failed(spu_context* c, const char* which) {
    std::fprintf(stderr, "[native-edgegeom] job manager service %s did not return to its link (pc=0x%05X sp=0x%05X)\n",
                 which, c->pc, c->gpr[1]._u32[0]);
    std::fflush(stderr);
    std::abort();
}

struct Saved {
    u128 gpr[128];
    uint32_t int_enable;
};

bool run(spu_context* c) {
    const uint64_t t0 = stats ? clock_ns() : 0;
    /* Check 1: the resident module and the target (the policy's identity is checked when the
     * payload-override lift step is applied). The runtime's residency record for a verified
     * streamed region spans the lifted code only (tools/wws_job_lift.py registers code_end minus
     * the load base), so the record must cover the entry inside the module image, not equal the
     * image size. Whether its code matches is the dispatcher's own resolver's answer: it compares
     * a pending region once per load, exactly as the lifted dispatch that would follow does. */
    const spu_context* ctx = c;
    int slot = -1;
    for (int i = 0; i < 4; ++i) {
        const auto& m = ctx->resident_code[i];
        if (m.image_id && m.lsa == kModuleLs && m.source_ea == kModuleEa && m.verify_state &&
            m.size > kEntry - kModuleLs && m.size <= kModuleImage)
            slot = i;
    }
    const bool resolved = slot >= 0 && c->ls == c->ls_store && spu_lifted_lookup(c, kEntry);
    if (!resolved || c->resident_code[slot].verify_state != kResidencyVerified) {
        early_refusal(kIdentity);
        static std::atomic<unsigned> shown{0};
        if (stats && shown.fetch_add(1, std::memory_order_relaxed) < 4) {
            /* Diagnostics only: what the residency records held when identity failed. */
            for (int i = 0; i < 4; ++i) {
                const auto& m = ctx->resident_code[i];
                std::fprintf(stderr, "[native-edgegeom] identity: slot %d image=%d lsa=0x%05X size=0x%X source=0x%08X state=%d%s\n",
                             i, m.image_id, m.lsa, m.size, m.source_ea, m.verify_state, i == slot ? " (module)" : "");
            }
            std::fprintf(stderr, "[native-edgegeom] identity: resolver %s\n", resolved ? "found the entry" : "refused the entry");
        }
        return false;
    }

    const uint32_t context = c->gpr[3]._u32[0] & SPU_LS_MASK;
    /* On this frame, not per thread: finish may run other job-manager code, including another
     * invocation of this job on the same thread, before it returns here. */
    Saved saved;
    std::memcpy(saved.gpr, c->gpr, sizeof saved.gpr);
    saved.int_enable = c->int_enable;
    const uint32_t sp = saved.gpr[1]._u32[0];
    if ((sp & 15u) || sp < 0x1000u + kFrame || sp >= SPU_LS_SIZE) { early_refusal(kInputs); return false; }

    /* Every register as at entry: a refusal hands the lifted job exactly its entry state. */
    auto restore = [&] {
        std::memcpy(c->gpr, saved.gpr, sizeof saved.gpr);
        c->int_enable = saved.int_enable;
        c->pc = kEntry;
    };
    /* Acquire the buffers as the job does, on a frame below the entry stack. */
    for (auto& w : c->gpr[1]._u32) w -= kFrame;
    std::memcpy(c->ls + (c->gpr[1]._u32[0] & SPU_LS_MASK), &saved.gpr[1], 16);   /* back chain */
    /* A pending transfer would make the nested dispatch below ambiguous; the lifted job starts
     * with none. Refuse before the first call if one is set. */
    if (g_spu_trampoline_fn) { restore(); early_refusal(kService); return false; }
    const int s = service(c, context, kSlotGetBuffer, 0, 1, 0, 1, true);
    if (s) service_failed(c, "get buffer 1");
    const u128 buffer1 = c->gpr[3];
    if (service(c, context, kSlotGetBuffer, 0, 3, 0, 0, true)) service_failed(c, "get buffer 3");
    const u128 buffer3 = c->gpr[3];

    /* Inputs (section "Job API calling contract", buffer descriptor). */
    const uint32_t b1 = (buffer1._u32[1] >> 16) * 4u, b1_len = (buffer1._u32[1] & 0xFFFFu) * 4u;
    const uint32_t b3 = (buffer3._u32[1] >> 16) * 4u, b3_len = (buffer3._u32[1] & 0xFFFFu) * 4u;
    Inputs in;
    const uint32_t userdata = ls32(c, context + kCtxUserdata) & SPU_LS_MASK;
    bool inputs_ok = b1_len >= 192 && b1 + b1_len <= SPU_LS_SIZE && userdata + 192 <= SPU_LS_SIZE &&
                     b3 + b3_len <= SPU_LS_SIZE;
    if (inputs_ok) {
        in.userdata = c->ls + userdata;
        const uint32_t list = b1 + b1_len - 192;
        uint32_t at = b1;
        for (unsigned k = 0; k < 24 && inputs_ok; ++k) {
            const uint32_t len = ls32(c, list + 8 * k), addr = ls32(c, list + 8 * k + 4);
            if (len > list - at) { inputs_ok = false; break; }
            in.slot[k] = Stream{c->ls + at, len, addr};
            at += len;
        }
    }
    static thread_local Engine engine;
    Prepared p;
    Reason reason = inputs_ok ? engine.prepare(in, p) : kInputs;
    if (stats && (reason == kConfiguration || reason == kMode)) {
        /* Diagnostics only: the configuration bytes, output-layout header, mode word, flavour and
         * group of the first few configuration or mode refusals, to extend the specification. */
        static std::atomic<unsigned> shown{0};
        if (shown.fetch_add(1, std::memory_order_relaxed) < 8) {
            const Stream& cs = in.slot[19];
            const Stream& ls = in.slot[0];
            char text[160]; int at = 0;
            for (uint32_t i = 0; i < 16 && i < cs.size; ++i) at += std::snprintf(text + at, sizeof text - at, "%02x", cs.data[i]);
            std::fprintf(stderr, "[native-edgegeom] %s: cfg=%s layout_size=%u layout=%02x%02x mode=0x%X flavour=%u group=%u\n",
                         reason_name(reason), at ? text : "-", ls.size, ls.size > 0 ? ls.data[0] : 0, ls.size > 1 ? ls.data[1] : 0,
                         ls32(c, userdata + 0xAC), c->ls[userdata + 0xA5], c->ls[userdata + 0xA7]);
        }
    }
    Kind kind = p.kind;
    /* Configuration is checked before kind selection. A known skinning
     * selector and group can still identify a refused job for the lab. */
    if (stats && reason == kConfiguration && in.slot[19].size >= 16 &&
        in.slot[19].data[6] == 0x11 && (in.userdata[0xA7] == 7 || in.userdata[0xA7] == 11))
        kind = kSkinned;

    /* Staging: the invocation owns buffers 1 and 3 until release, and every input has been
     * consumed into host memory by now, so buffer 1 and the buffer 3 that directly follows it are
     * one staging area (small jobs get small buffers). Ring line, label word, hole, then a window
     * for the data, which goes out in pieces of at most the window's size. */
    const bool joined = b3 == b1 + b1_len;
    const uint32_t area = joined || b1_len >= b3_len ? b1 : b3;
    const uint32_t area_end = joined ? b3 + b3_len : area == b1 ? b1 + b1_len : b3 + b3_len;
    const uint32_t stage = (area + 127u) & ~127u;
    /* The ring line and label word are staged in this invocation's own frame, between the
     * services' caller area and the entry stack pointer, never in the buffers: a ring refusal
     * hands the lifted job its untouched inputs. The buffers are written only once nothing can
     * refuse any more. */
    const uint32_t frame = c->gpr[1]._u32[0] & SPU_LS_MASK;
    const uint32_t ring_lsa = (frame + 32u + 127u) & ~127u, label_lsa = ring_lsa + 128;
    /* The hole (up to 255 units: large draws need many batches) is staged first, then the data
     * window. */
    const uint32_t hole_lsa = stage, window = (stage + (p.hole_address & 127u) + p.hole_bytes + 127u) & ~127u;
    const uint32_t window_len = area_end > window ? std::min<uint32_t>(kMaxDma, (area_end - window) & ~127u) : 0;
    if (reason == kHandled && (window_len < 128 || p.hole_bytes > kMaxHole)) reason = kInputs;

    uint32_t X = 0, x_offset = 0, label = 0, line = 0;
    LabelProgress progress;
    uint64_t wait_ns = 0;
    if (reason == kHandled && p.request) {
        /* Section 6: reserve the ring line, place the request, write it back conditionally. */
        const uint32_t spu = ls32(c, context + kCtxSpu);
        line = p.ring_table + 0x80u * (spu + 1u);
        JobWait wait;
        uint64_t losses = 0;
        bool inspected = false;
        unsigned sample = 0;
        uint8_t record[128];
        auto reserve = [&](uint32_t address) {
            mfc(c, MFC_GETLLAR_CMD, ring_lsa, address, 128);
            (void)spu_rdch(c, MFC_RdAtomicStat);
            std::memcpy(record, c->ls + ring_lsa, sizeof record);
            return read_ring(record);
        };
        for (;;) {
            if ((wait.started() || losses) && stopping()) {
                reason = kRingStopped;
                break;
            }
            if (wait.started()) ++wait.probes;
            RingRecord ring = reserve(line);
            uint32_t consumed = 0;
            Allocation a = allocate(ring, p.request, nullptr, &X, &consumed);
            const bool spare_only = a == Allocation::kSpareOnly;
            if (a == Allocation::kInvalid || (!spare_only && (ring.label < 0xB0000000u || (ring.label & 3u)))) {
                reason = kInputs;
                break;
            }
            if (a == Allocation::kNeedsRefresh) {
                /* Unknown U needs initialization before the ordinary refresh.
                 * Alternate two private words. Both SDKs halt a long sequence
                 * of identical (EA, LSA) ordinary transfers, ignoring GETLLAR. */
                unsigned reads = ring.consumed == 0 && !wait.started() ? 2 : 1;
                do {
                    const uint32_t lsa = label_lsa + 16 * (sample++ & 1u) + (ring.label & 15u);
                    mfc(c, MFC_GET_CMD, lsa, ring.label, 4); wait_tag(c);
                    const uint32_t fresh = ls32(c, lsa);
                    a = allocate(ring, p.request, &fresh, &X, &consumed);
                    if (wait.started() || (a == Allocation::kFull && reads == 1))
                        progress.observe(ring.label, fresh);
                } while (a == Allocation::kFull && --reads);
            }
            // A stop can arrive during the very refresh that made space.
            if (wait.started() && stopping()) {
                reason = kRingStopped;
                break;
            }
            if (spare_only || (a == Allocation::kFull && !inspected)) {
                /* The own candidate was unusable. Replacing its reservation
                 * is safe because any retry starts with a new snapshot. */
                const uint32_t capacity = ring.end - ring.start;
                ring = reserve(p.ring_table);
                if (!inspected) observe_spare(ring, record, p.request, capacity);
                inspected = true;
            }
            if (a == Allocation::kFull) {
                if (retry_ring(wait, kind, in, line, progress, true)) continue;
                reason = stopping() ? kRingStopped : kRingFull;
                break;
            }
            if (spare_only) {
                /* No consumer can free a linear spare. A miss completes the
                 * empty hole without writing either record or issuing a label. */
                if (!ring.top || uint64_t(ring.top) + p.request > ring.end) {
                    p.surviving = p.request = 0;
                    if (!force_refuse.all) ring_omitted.fetch_add(1, std::memory_order_relaxed);
                    break;
                }
                if (ring.top < ring.start || ring.location > 1 || (ring.top & 127u) ||
                    uint64_t(ring.start_offset) + (ring.top - ring.start) + p.request > 0x80000000ull) {
                    reason = kInputs;
                    break;
                }
                X = ring.top;
                consumed = ring.consumed;  /* preserve unused word */
            }
            /* Count this draw only on its first placement, never on a lost-store retry. */
            if (force_refuse.all || (force_refuse.wind_interval && kind == kWind && losses == 0 &&
                (wind_draws.fetch_add(1, std::memory_order_relaxed) + 1) % force_refuse.wind_interval == 0)) {
                reason = kForced;
                break;
            }
            write_ring(record, X + p.request, consumed);
            std::memcpy(c->ls + ring_lsa, record, sizeof record);
            mfc(c, MFC_PUTLLC_CMD, ring_lsa, spare_only ? p.ring_table : line, 128);
            if (spu_rdch(c, MFC_RdAtomicStat)._u32[0] & 1u) {
                wait.stall = {};  // placement fit, only the reservation failed
                if (++losses < 64) continue;
                if (losses == 64) losses_64.fetch_add(1, std::memory_order_relaxed);
                if (ring_budget_ns != RingWait::unlimited) { reason = kRingContention; break; }
                if (retry_ring(wait, kind, in, line, progress, false)) continue;
                reason = kRingStopped;
                break;
            }
            x_offset = X - ring.start + ring.start_offset;
            if (spare_only) {
                p.location = ring.location;
                spare_draws.fetch_add(1, std::memory_order_relaxed);
            } else label = ring.label;
            break;
        }
        if (stats && wait.started()) {
            wait_ns = clock_ns() - wait.start_ns;
            auto& times = reason == kHandled ? ring_recovered[kind] : ring_refused[kind];
            times.add(wait_ns, wait.probes);
        }
    }
    /* Diagnostic: an invocation that draws nothing reserves no ring line, so it is forced to
     * refuse here, before its hole is written (otherwise about 6% of invocations escaped). */
    if (reason == kHandled && !p.request && force_refuse.all) reason = kForced;
    if (reason != kHandled) {
        /* Refusal after acquisition: the lifted job runs from its entry and repeats the calls. */
        restore();
        if (stats && stop.load(std::memory_order_relaxed) != Stop::stalled) {
            /* A configuration refusal precedes preparation of the ring pointer.
             * Recover the record address from local inputs only, without a DMA. */
            if (inputs_ok && !line && !(ls32(c, userdata + 0x94) & 2u))
                line = ls32(c, userdata + 0x94) + 0x80u * (ls32(c, context + kCtxSpu) + 1u);
            log_event(reason, kind, inputs_ok ? &in : nullptr, line, wait_ns, progress);
        }
        count(kind, reason, 0);
        return false;
    }

    /* Section 7: data, in windows of at most 16 KiB. */
    if (p.request) {
        const uint32_t total = p.index_bytes + p.vertex_bytes;
        for (uint32_t done = 0; done < total;) {
            const uint32_t n = std::min(window_len, total - done);
            std::memcpy(c->ls + window, p.data + done, n);
            mfc(c, MFC_PUT_CMD, window, X + done, (n + 15u) & ~15u);
            wait_tag(c);
            done += n;
        }
        if (!label && !p.location) {  /* local spare, data before the hole */
            mfc(c, MFC_GET_CMD, window, X, 4);
            wait_tag(c);
        }
    }
    /* Section 8 and 9: the hole, every line's first word last. */
    uint8_t hole[kMaxHole];
    Engine::build_hole(p, X, x_offset, label, hole);
    const uint32_t H = p.hole_address, hole_base = hole_lsa + (H & 127u);
    std::memcpy(c->ls + hole_base, hole, p.hole_bytes);
    for (uint32_t seg = H; seg < H + p.hole_bytes; seg = (seg + 128u) & ~127u) {
        const uint32_t end = std::min(H + p.hole_bytes, (seg + 128u) & ~127u), l = hole_base + (seg - H);
        mfc(c, MFC_PUT_CMD, l + 4, seg + 4, 4);
        mfc(c, MFC_PUT_CMD, l + 8, seg + 8, 8);
        if (end - seg > 16) mfc(c, MFC_PUT_CMD, l + 16, seg + 16, end - seg - 16);
    }
    wait_tag(c);
    std::atomic_thread_fence(std::memory_order_release);
    for (uint32_t seg = H; seg < H + p.hole_bytes; seg = (seg + 128u) & ~127u)
        mfc(c, MFC_PUTF_CMD, hole_base + (seg - H), seg, 4);
    wait_tag(c);

    if (stats && RingWaitTimes::long_wait(wait_ns))
        log_event(kHandled, kind, &in, line, wait_ns, progress);

    /* Hand back: release buffer 3, finish, and return as the job does. */
    if (service(c, context, kSlotRelease, 0, 3, 0, 0, false)) service_failed(c, "release buffer 3");
    /* Counted before finish: the job manager may continue elsewhere from inside finish instead
     * of returning, exactly as it may from the lifted job's own call. */
    count(kind, kHandled, stats ? clock_ns() - t0 : 0);
    if (service(c, context, kSlotFinish, 0, 0, 0, 0, false)) service_failed(c, "finish");
    const uint32_t result = c->gpr[3]._u32[0] & 0xFFFFu;
    const uint32_t enable = c->int_enable;
    restore();
    c->int_enable = enable;
    c->gpr[3] = spu_make_preferred_u32(result);   /* no return value is defined; finish's result */
    c->pc = saved.gpr[0]._u32[0] & SPU_LS_MASK;
    return true;
}

bool payload_override(void* opaque, uint32_t target) {
    if (!enabled || target != kEntry) return false;
    return run(static_cast<spu_context*>(opaque));
}

#if MAG_EDGEGEOM_NATIVE_PM
/* The native policy module offers each job entry to its payload hook before entering the job,
 * with the job's registers in place and r0 at its job-return address: the same override, handed
 * the same entry the lifted policy's payload call would hand it. */
int native_pm_payload(spu_context* c, uint32_t entry) { return payload_override(c, entry) ? 1 : 0; }
/* Inert unless the runtime's native policy modules are selected. */
bool native_pm_selected() {
    const char* e = std::getenv("PS3RECOMP_SPURS_NATIVE_PM");
    return e && *e && std::strcmp(e, "0") != 0;
}
#endif

struct Register {
    Register() {
        if (!enabled) return;
        MagExtensionCallbacks callbacks{};
        callbacks.payload_override = payload_override;
        callbacks.stop = on_stop;
        if (stats || ring_budget_ns == RingWait::unlimited) callbacks.frame_poll = on_frame;
        if (mag_extension_register(&callbacks) != 0) {
            std::fprintf(stderr, "[native-edgegeom] could not register the payload override; the lifted job runs\n");
            return;
        }
        std::fprintf(stderr, "[native-edgegeom] enabled (requires the payload-override lift step)\n");
#if MAG_EDGEGEOM_NATIVE_PM
        if (native_pm_selected()) {
            spurs_native_pm_set_payload_hook(native_pm_payload);
            std::fprintf(stderr, "[native-edgegeom] also offered to native SPURS policy modules (PS3RECOMP_SPURS_NATIVE_PM)\n");
        }
#endif
    }
} registration;

}  // namespace

#ifdef MAG_EDGEGEOM_BENCH
bool mag_edgegeom_bench_sleep(uint64_t ns) { return ring_sleep(ns); }
#endif
