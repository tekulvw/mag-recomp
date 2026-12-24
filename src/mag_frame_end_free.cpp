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
constexpr uint32_t guest_low = 0x10000, guest_high = 0x10000000;  /* the engine's own data */

using Counter = std::atomic<uint64_t>;
Counter frames;       /* frame ends with a job record to free */
Counter not_taken;    /* ... whose job no SPU had taken up: the freeze, without the wait */
Counter running;      /* ... whose job was taken up but not finished */
Counter waited_ns;    /* time in the call for those two */
Counter longest_ns;
Counter reported;     /* pending jobs already in the log */
uint64_t call_started_ns;  /* 0 when the job was not pending */
uint64_t reported_ns;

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

enum class Job { none, done, running, not_taken };

Job job_state() {
    const uint32_t record = vm_read32(site.job + job_last_record);
    if (!in_guest(record) || vm_read32(record + record_owner) != site.job ||
        vm_read32(record + record_list) != site.own_list)
        return Job::none;
    const uint32_t line = vm_read32(site.own_list);
    if (!in_guest(line)) return Job::none;
    const uint32_t end = vm_read16(record + record_end);
    if (vm_read16(line + line_taken) < end) return Job::not_taken;
    for (uint32_t lane = 0; lane < lanes; ++lane)
        if (vm_read16(line + line_lanes + 2 * lane) < end) return Job::running;
    return Job::done;
}

void report() {
    const uint64_t waiting = get(not_taken), busy = get(running);
    reported.store(waiting + busy, std::memory_order_relaxed);
    std::fprintf(stderr, "[mag frame end] wait %s: job still pending at %llu of %llu frame ends "
                         "(%llu not taken up, %llu running); %.1f ms in the call in all, longest %.2f ms\n",
                 wait_for_job() ? "on" : "off", (unsigned long long)(waiting + busy), (unsigned long long)get(frames),
                 (unsigned long long)waiting, (unsigned long long)busy, double(get(waited_ns)) / 1e6,
                 double(get(longest_ns)) / 1e6);
}

void report_at_exit() {
    if (get(not_taken) + get(running) != get(reported)) report();
}

}  // namespace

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
    const Job state = job_state();
    if (state != Job::none) add(frames);
    if (state == Job::not_taken || state == Job::running) {
        add(state == Job::not_taken ? not_taken : running);
        call_started_ns = now_ns();
        /* Said before the call: without the wait, the main thread may never log again. */
        if (state == Job::not_taken && get(not_taken) == 1) {
            std::fprintf(stderr, "[mag frame end] frame end %llu is the first whose job no SPU had taken up; %s\n",
                         (unsigned long long)get(frames),
                         wait_for_job() ? "waiting for it" : "MAG_FRAME_END_JOB_WAIT=0: freeing it without waiting");
            std::fflush(stderr);
        }
    }
    if (wait_for_job()) ctx->gpr[4] = site.own_list;
}

extern "C" void mag_frame_end_job_freed(void) {
    if (!call_started_ns) return;
    const uint64_t now = now_ns(), took = now - call_started_ns;
    call_started_ns = 0;
    add(waited_ns, took);
    if (took > get(longest_ns)) longest_ns.store(took, std::memory_order_relaxed);
    if (!reported_ns) std::atexit(report_at_exit);
    /* The first pending job, then at most a line a minute while there are more. */
    if (!reported_ns || now - reported_ns >= 60000000000ull) {
        reported_ns = now;
        report();
    }
}
