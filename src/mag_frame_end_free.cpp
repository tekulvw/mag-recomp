/* The frame-end job free (docs/frame-end-job-free.md).
 *
 * Once a frame, just before it submits the frame's last job, the engine frees the record of an
 * earlier SPU job of that frame. The free waits for the job, unless the job list the caller names
 * is completely done. This one call names a list the job is not in, normally empty, so it never
 * waits. If no SPU has taken the job up yet, the last job is given the freed record, the earlier
 * job never runs, and the main thread waits for the last job for ever.
 *
 * tools/frame_end_free_hooks.py adds the two calls below around that one call. Only the guest's
 * main thread makes them; the counters are atomic for the report at exit. */
#include "ppu_recomp.h"

#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <initializer_list>

namespace {

/* Guest addresses of the job's template, the list the call names and the list the job is in. */
struct Site { uint32_t job, named_list, own_list; };
#if defined(MAG_RETAIL_V212)
constexpr Site site = {0x0176A430, 0x01768CF0, 0x01768C00};
#else
constexpr Site site = {0x01F6C560, 0x01E82EF0, 0x01E82E00};
#endif

/* The engine's structures, as far as the hook reads them (both retail versions). */
constexpr uint32_t job_last_record = 0x94, job_list = 0x9C;
constexpr uint32_t record_owner = 648, record_end = 672, record_list = 676;
/* The job entries' counters in a list's cache line: entries taken up so far, then per SPU the
 * entry it is working on (or a value above every entry). */
constexpr uint32_t line_taken = 0x72, line_lanes = 0x74, lanes = 6;
/* Where the engine keeps its data: records in its image, a list's cache line in a heap (0x155EBE00 on
 * 2.12). From guest_high up the guest has no memory of its own. */
constexpr uint32_t guest_low = 0x10000, guest_high = 0x30000000;

/* One log line covers this long, from the first pending job after the line before it. */
#ifndef MAG_FRAME_END_LOG_SECONDS
#define MAG_FRAME_END_LOG_SECONDS 60
#endif
constexpr uint64_t log_ns = MAG_FRAME_END_LOG_SECONDS * 1000000000ull;

using Counter = std::atomic<uint64_t>;
struct Counts {
    Counter frames;     /* frame ends with a job record to free */
    Counter not_taken;  /* ... whose job no SPU had taken up: the freeze, without the wait */
    Counter running;    /* ... whose job was taken up but not finished */
    Counter call_ns;    /* time in the call for those two */
    Counter longest_ns;
};
Counts session, period;
uint64_t call_started_ns;    /* 0 when the job was not pending */
uint64_t period_started_ns;  /* 0 until a job is pending */

uint64_t get(const Counter &c) { return c.load(std::memory_order_relaxed); }
void add(Counter &c, uint64_t n = 1) { c.store(get(c) + n, std::memory_order_relaxed); }

uint64_t now_ns() {
    return uint64_t(std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count());
}

/* MAG_FRAME_END_JOB_WAIT=0 keeps the original call; anything else, or unset, waits. */
bool wait_for_job() {
    static const bool on = [] {
        const char *value = std::getenv("MAG_FRAME_END_JOB_WAIT");
        return !(value && !std::strcmp(value, "0"));
    }();
    return on;
}

bool in_guest(uint32_t address) { return address >= guest_low && address < guest_high && !(address & 3); }

enum class Job { none, done, running, not_taken, unreadable };

Job job_state() {
    /* The job's last record. The engine can submit the job twice in a frame; both records are in this
     * list, so when the last one is done the first one is too. */
    const uint32_t record = vm_read32(site.job + job_last_record);
    if (!record) return Job::none;
    if (!in_guest(record)) return Job::unreadable;
    if (vm_read32(record + record_owner) != site.job || vm_read32(record + record_list) != site.own_list)
        return Job::none;
    const uint32_t line = vm_read32(site.own_list);
    if (!in_guest(line)) return Job::unreadable;
    const uint32_t end = vm_read16(record + record_end);
    if (vm_read16(line + line_taken) < end) return Job::not_taken;
    for (uint32_t lane = 0; lane < lanes; ++lane)
        if (vm_read16(line + line_lanes + 2 * lane) < end) return Job::running;
    return Job::done;
}

uint64_t pending(const Counts &c) { return get(c.not_taken) + get(c.running); }

/* The period's line; the next period starts with the next pending job. */
void report() {
    std::fprintf(stderr, "[mag frame end] wait %s: job still pending at %llu of %llu frame ends in %.0f s "
                         "(%llu not taken up, %llu running), %.2f ms in the call, longest %.2f ms; "
                         "session: %llu of %llu, %.2f ms, longest %.2f ms\n",
                 wait_for_job() ? "on" : "off", (unsigned long long)pending(period),
                 (unsigned long long)get(period.frames), double(now_ns() - period_started_ns) / 1e9,
                 (unsigned long long)get(period.not_taken), (unsigned long long)get(period.running),
                 double(get(period.call_ns)) / 1e6, double(get(period.longest_ns)) / 1e6,
                 (unsigned long long)pending(session), (unsigned long long)get(session.frames),
                 double(get(session.call_ns)) / 1e6, double(get(session.longest_ns)) / 1e6);
    for (Counter *c : {&period.frames, &period.not_taken, &period.running, &period.call_ns, &period.longest_ns})
        c->store(0, std::memory_order_relaxed);
    period_started_ns = 0;
}

void report_at_exit() {
    if (pending(period)) report();
}

}  // namespace

/* LAB ONLY: src/lab_frame_end_race.cpp sets these. `named` is the list the engine named, `passed`
 * the one the call is made with. */
extern "C" {
void (*mag_lab_frame_end_before)(uint32_t named, uint32_t passed);
void (*mag_lab_frame_end_after)(void);
}

extern "C" void mag_frame_end_job_free(ppu_context *ctx) {
    call_started_ns = 0;
    const uint32_t job = uint32_t(ctx->gpr[3]), list = uint32_t(ctx->gpr[4]);
    const uint32_t own_list = vm_read32(site.job + job_list);
    if (!own_list) return;  /* the job was never submitted: nothing to free */
    /* Act only on the exact call this was written for, and only while the job's own template
     * agrees about its list. */
    if (job != site.job || list != site.named_list || own_list != site.own_list) {
        static bool said;
        if (!said)
            std::fprintf(stderr, "[mag frame end] unexpected job 0x%08X, list 0x%08X or own list 0x%08X; "
                                 "the original call is kept\n", job, list, own_list);
        said = true;
        return;
    }
    if (period_started_ns && now_ns() - period_started_ns >= log_ns) report();
    const Job state = job_state();
    if (state == Job::unreadable) {
        static bool said;
        if (!said)
            std::fprintf(stderr, "[mag frame end] unexpected record 0x%08X or list line 0x%08X: pending jobs are "
                                 "not counted\n", vm_read32(site.job + job_last_record), vm_read32(site.own_list));
        said = true;
    }
    const bool busy = state == Job::not_taken || state == Job::running;
    if (busy) {
        call_started_ns = now_ns();
        if (!period_started_ns) period_started_ns = call_started_ns;
    }
    for (Counts *counts : {&session, &period}) {
        if (state == Job::none || state == Job::unreadable || (counts == &period && !period_started_ns)) continue;
        add(counts->frames);
        if (busy) add(state == Job::not_taken ? counts->not_taken : counts->running);
    }
    /* Said before the call: without the wait, the main thread may never log again. */
    if (state == Job::not_taken && get(session.not_taken) == 1) {
        std::fprintf(stderr, "[mag frame end] frame end %llu is the first whose job no SPU had taken up; %s\n",
                     (unsigned long long)get(session.frames),
                     wait_for_job() ? "waiting for it" : "MAG_FRAME_END_JOB_WAIT=0: freeing it without waiting");
        std::fflush(stderr);
    }
    /* Whatever the state above: the count is only for the log. */
    if (wait_for_job()) ctx->gpr[4] = site.own_list;
    if (mag_lab_frame_end_before) mag_lab_frame_end_before(list, uint32_t(ctx->gpr[4]));
}

extern "C" void mag_frame_end_job_freed(void) {
    if (mag_lab_frame_end_after) mag_lab_frame_end_after();
    if (!call_started_ns) return;
    const uint64_t took = now_ns() - call_started_ns;
    call_started_ns = 0;
    for (Counts *counts : {&session, &period}) {
        add(counts->call_ns, took);
        if (took > get(counts->longest_ns)) counts->longest_ns.store(took, std::memory_order_relaxed);
    }
    static const bool at_exit = !std::atexit(report_at_exit);
    (void)at_exit;
}
