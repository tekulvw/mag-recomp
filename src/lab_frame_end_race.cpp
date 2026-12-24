/* LAB ONLY (branch lab/frame-end-race-v10, never merged). Retail v1.0 and 2.12. Opens the race that
 * src/mag_frame_end_free.cpp closes, on purpose, and records what really happened
 * (docs/lab-frame-end-free-proof.md).
 *
 * MAG_LAB_JOB_PICKUP_DELAY_MS=N (1 to 200) or MAG_LAB_JOB_PICKUP_DELAY_US=N (1 to 200000), whole
 * numbers, never both: SPUs entering the engine's main job list stay out of it while the frame's
 * first job is submitted and not taken up, until the main thread makes the frame-end call that frees
 * the job's record, and for N more after the start of that call. So the job is still pending at the
 * call, with the wait or without it. In a frame with a depth flush the main thread waits for the SPUs
 * before it gets there, so the hold ends at once; no hold lasts longer than 100 ms before the call.
 * Unset or 0: no hold. Any other value ends the process with exit code 2.
 *
 * MAG_LAB_JOB_TRACE=1: also records each run of the first job and of the flush job, and every change
 * of the flush jobs' kick slots (one host core spins for that). The last records are written out
 * when a flush job starts with a slot that is not active, when one uses its mailbox (its assertions
 * do), or when no frame end follows for 10 seconds.
 *
 * With neither the hold nor the trace asked for, this file prints one line and does nothing else: no
 * thread, no hook, no change to the job manager. With either, it first checks the engine's code, job
 * modules and address words in guest memory against the retail build it was written for, and ends the
 * process with exit code 2 if anything differs or the native job manager is off.
 *
 * The frame-end calls are then counted and logged by a thread of their own: the main thread and the
 * SPUs only write to memory, so logging does not move the race. */
#include "mag_extension.h"
#include "spu_context.h"
#include "spurs_native_pm.h"

#include <atomic>
#include <cerrno>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <initializer_list>
#include <thread>
#if defined(_M_X64) || defined(__x86_64__)
#include <immintrin.h>
#endif

extern "C" {
void spu_halt(spu_context *);
extern uint8_t *vm_base;
extern void (*mag_lab_frame_end_before)(uint32_t named, uint32_t passed);
extern void (*mag_lab_frame_end_after)(void);
}

namespace {

/* Guest ranges of the retail build, by FNV-1a 64 of their bytes, and guest words by value. */
struct Code { uint32_t address, size; uint64_t fnv; };
struct Word { uint32_t address, value; };

/* Every address below was read from that build's own executable. */
#if defined(MAG_RETAIL_V212)
constexpr const char build_name[] = "retail 2.12";
constexpr uint32_t first_job = 0x0176A430, last_job = 0x01769730, depth_job = 0x01769800,
                   main_list = 0x01768C00, first_module = 0x0141AF80, flush_module = 0x01362900,
                   kick_slots = 0x01687E80, gates[] = {0x01768904, 0x01768974, 0x01768914, 0x01768934};
#ifndef MAG_LAB_RACE_CODE
constexpr Code code[] = {
    {0x001B3114, 0x66C, 0x354DA02E3369B642ull},  // submits the first job
    {0x001B7518, 0x7E0, 0x10E13B055F22392Full},  // makes the frame-end call
    {0x00B39E98, 0x250, 0x99D30DD68CD13BC9ull},  // frees job records
    {0x001A5BA8, 0xCC, 0x7F26D435E7839E13ull},  // waits for one record
    {0x001B8270, 0x3D4, 0xE4F9A427E1684CA0ull},  // fills in a flush job and its kick slot
    {0x001AB8A8, 0x12C, 0x842E56A3171F7F91ull},  // waits for the depth flush
    {0x0141AF80, 0xB90, 0xA8CBDB4A35C46A3Cull},  // first job module
    {0x01362900, 0x165E0, 0x30A659E44F9D9A66ull},  // flush job module
};
#endif
/* The engine's own words that hold the addresses above. */
constexpr Word words[] = {
    {0x015EE98C, 0x0176A430}, {0x015EEA1C, 0x01768CF0}, {0x015EE5D0, 0x01768C00}, {0x015EE5D8, 0x01769730},
    {0x015EE5CC, 0x01769800}, {0x015EEB00, 0x01687E00}, {0x0161CEAC, 0x0141AF80}, {0x0161CEB0, 0x00000B90},
    {0x0161CE10, 0x01362900}, {0x0161CE14, 0x000165E0}, {0x015EE9F8, 0x01768900}, {0x015EE9FC, 0x01768970},
    {0x015EE7BC, 0x01768910}, {0x015EEA00, 0x01768930}};
#else
constexpr const char build_name[] = "retail v1.0";
constexpr uint32_t first_job = 0x01F6C560, last_job = 0x01F6B930, depth_job = 0x01F6BA00,
                   main_list = 0x01E82E00, first_module = 0x019BBD80, flush_module = 0x01904800,
                   kick_slots = 0x01F92700, gates[] = {0x01E0EB04, 0x01E0EB74, 0x01E0EB14, 0x01E0EB34};
#ifndef MAG_LAB_RACE_CODE
constexpr Code code[] = {
    {0x00D0C944, 0x71C, 0x887CDC7C5BE259DEull},  // submits the first job
    {0x00D10EB8, 0x800, 0x3FB2673AAB449DFCull},  // makes the frame-end call
    {0x00DFD2DC, 0x248, 0x2304CA458E0688DBull},  // frees job records
    {0x0023D7D0, 0x124, 0xEACEE3F63062B076ull},  // waits for one record
    {0x00D122C4, 0x3F4, 0x41E64FA1FAA7AAD4ull},  // fills in a flush job and its kick slot
    {0x00CFE5D0, 0x150, 0xBC0E502FE33A3E48ull},  // waits for the depth flush
    {0x019BBD80, 0xC90, 0x8A9DF45932A44BE8ull},  // first job module
    {0x01904800, 0x16660, 0x6F1DCD94767FCE5Cull},  // flush job module
};
#endif
/* The engine's own words that hold the addresses above. */
constexpr Word words[] = {
    {0x01B926EC, 0x01F6C560}, {0x01B92788, 0x01E82EF0}, {0x01B92590, 0x01E82E00}, {0x01B92300, 0x01F6B930},
    {0x01B922F8, 0x01F6BA00}, {0x01B92880, 0x01F72680}, {0x01B92150, 0x019BBD80}, {0x01B92154, 0x00000C90},
    {0x01B920C0, 0x01904800}, {0x01B920C4, 0x00016660}, {0x01B9274C, 0x01E0EB04}, {0x01B92760, 0x01E0EB74},
    {0x01B924E4, 0x01E0EB10}, {0x01B92754, 0x01E0EB30}};
#endif
#ifdef MAG_LAB_RACE_CODE  /* the test's own bytes */
constexpr Code code[] = {MAG_LAB_RACE_CODE};
#endif
constexpr uint32_t kick_count = kick_slots + 0x80, slots = 16;
constexpr uint32_t portion_ls = 0xC00, user_ls = 0xC50;

constexpr long max_us = 200000, spin_below_us = 5000;
constexpr uint64_t cap_ns = 100000000;
long delay_us;
bool trace;
std::atomic<uint32_t> main_wid{~0u};  /* the workload that runs the main list */

uint32_t rd32(uint32_t ea) {
    const uint8_t *p = vm_base + ea;
#if defined(__clang__) || defined(__GNUC__)
    return __builtin_bswap32(__atomic_load_n(reinterpret_cast<const uint32_t *>(p), __ATOMIC_ACQUIRE));
#else
    return _byteswap_ulong(*reinterpret_cast<const volatile uint32_t *>(p));
#endif
}
uint32_t rd16(uint32_t ea) { return rd32(ea & ~3u) >> (ea & 2 ? 0 : 16) & 0xFFFF; }
uint32_t ls32(const spu_context *c, uint32_t a) {
    const uint8_t *p = c->ls + (a & 0x3FFFC);
    return uint32_t(p[0]) << 24 | uint32_t(p[1]) << 16 | uint32_t(p[2]) << 8 | p[3];
}
bool in_data(uint32_t ea) { return ea >= 0x10000 && ea < 0x30000000 && !(ea & 3); }

uint64_t now_ns() {
    return uint64_t(std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count());
}

/* ---- the first job's state -------------------------------------------------------------- */

enum State : uint32_t { none, done, running, not_taken };
const char *const state_name[] = {"no record", "done", "running", "not taken up"};
struct Look { State state; uint32_t record, end, taken; };

State progress(uint32_t line, uint32_t end, uint32_t taken) {
    if (taken < end) return not_taken;
    for (uint32_t lane = 0; lane < 6; ++lane)
        if (rd16(line + 0x74 + 2 * lane) < end) return running;
    return done;
}
Look look() {
    Look l = {none, rd32(first_job + 0x94), 0, 0};
    const uint32_t line = rd32(main_list);
    if (!in_data(l.record) || !in_data(line) || rd32(l.record + 648) != first_job || rd32(l.record + 676) != main_list)
        return l;
    l.end = rd16(l.record + 672);
    l.taken = rd16(line + 0x72);
    l.state = progress(line, l.end, l.taken);
    return l;
}
/* A depth flush behind the first job: the main thread waits for it before the frame end. */
bool depth_follows(uint32_t end) {
    const uint32_t record = rd32(depth_job + 0x94);
    return in_data(record) && rd32(record + 648) == depth_job && rd32(record + 676) == main_list &&
           rd16(record + 672) > end;
}

/* ---- the event ring ---------------------------------------------------------------------- */

enum Kind : uint32_t { slot_change, job_start, job_end, call_start, call_end };
struct Event { std::atomic<uint64_t> seq; uint64_t ns; uint32_t kind, v[8]; };
constexpr uint64_t ring_size = 8192;
Event ring[ring_size];
std::atomic<uint64_t> written;

void put(Kind kind, uint32_t a = 0, uint32_t b = 0, uint32_t c = 0, uint32_t d = 0, uint32_t e = 0, uint32_t f = 0,
         uint32_t g = 0, uint32_t h = 0) {
    const uint64_t n = written.fetch_add(1);
    Event &ev = ring[n % ring_size];
    ev.seq.store(0);
    ev.ns = now_ns();
    ev.kind = kind;
    const uint32_t v[8] = {a, b, c, d, e, f, g, h};
    std::memcpy(ev.v, v, sizeof v);
    ev.seq.store(n + 1);
}

enum Reason : uint32_t { inactive_slot = 1, mailbox_used = 2, stalled = 4 };
std::atomic<uint32_t> reasons;

/* ---- the frame-end call (main thread only) ------------------------------------------------- */

struct Window { uint64_t frame, call_ns; Look before; uint32_t named, passed, taken_after, owner_after, state_after; };
constexpr uint32_t max_windows = 20;
Window windows[max_windows];
std::atomic<uint32_t> windows_ready;
std::atomic<uint64_t> frames, state_count[4], own_list_calls, blocked_calls, blocked_ns, longest_ns, freed_untaken;
std::atomic<uint64_t> frame_ns, hold_until;
std::atomic<bool> in_call;
std::atomic<uint64_t> holds, by_call, by_depth, by_cap, by_pickup;
Window current;
uint64_t call_ns;

void frame_end_before(uint32_t named, uint32_t passed) {
    current = {};
    current.before = look();
    current.named = named;
    current.passed = passed;
    current.frame = ++frames;
    put(call_start, uint32_t(current.frame), current.before.state, named, passed, current.before.taken,
        current.before.end, current.before.record, uint32_t(holds.load()));
    call_ns = now_ns();
    frame_ns = call_ns;
    if (delay_us && current.before.state == not_taken) hold_until = call_ns + uint64_t(delay_us) * 1000;
    in_call = true;
}

void frame_end_after() {
    if (!in_call) return;
    const uint64_t end_ns = now_ns();
    const Look &before = current.before;
    ++state_count[before.state];
    if (current.passed == main_list) ++own_list_calls;
    if (before.state == running || before.state == not_taken) {
        const uint32_t line = rd32(main_list);
        current.taken_after = rd16(line + 0x72);
        current.state_after = progress(line, before.end, current.taken_after);
        current.owner_after = rd32(before.record + 648);
        current.call_ns = end_ns - call_ns;
        ++blocked_calls;
        blocked_ns += current.call_ns;
        if (current.call_ns > longest_ns) longest_ns = current.call_ns;
        if (current.state_after == not_taken && current.owner_after != first_job) ++freed_untaken;
        const uint32_t n = windows_ready;
        if (before.state == not_taken && n < max_windows) {
            windows[n] = current;
            windows_ready = n + 1;
        }
    }
    put(call_end, uint32_t(current.frame), current.state_after, uint32_t((end_ns - call_ns) / 1000), current.taken_after,
        current.owner_after);
    frame_ns = end_ns;
    in_call = false;
}

/* ---- the hold (SPU threads) ------------------------------------------------------------------ */

void pause_briefly(bool spin) {
    if (!spin) { std::this_thread::sleep_for(std::chrono::microseconds(200)); return; }
#if defined(_M_X64) || defined(__x86_64__)
    _mm_pause();
#endif
}

int held_run(spu_context *c, const spurs_native_pm_run *a) {
    const bool main_line = uint32_t(a->wkl_data) == rd32(main_list);
    if (main_line) main_wid = a->wid;
    if (main_line && delay_us) {
        const uint64_t start = now_ns();
        bool held = false;
        std::atomic<uint64_t> *why = &by_pickup;
        for (;;) {
            const uint64_t now = now_ns();
            if (now < hold_until) why = &by_call;  /* also once the record is freed and used again */
            else {
                if (why == &by_call || in_call) break;
                const Look l = look();
                if (l.state != not_taken) break;
                if (depth_follows(l.end)) { why = &by_depth; break; }
                if (now - start >= cap_ns) { why = &by_cap; break; }
            }
            held = true;
            /* Spun while the call may come, unless the delay is long enough for a sleep's error. */
            pause_briefly(delay_us < spin_below_us);
        }
        if (held) { ++holds; ++*why; }
    }
    return spurs_wwsjm_native()->run(c, a);
}

/* ---- job runs and kick slots ------------------------------------------------------------------ */

spurs_native_pm_payload_fn previous;
thread_local bool inside;

int job_hook(spu_context *c, uint32_t entry) {
    if (inside) return 0;
    const uint32_t context = c->gpr[3]._u32[0], module = ls32(c, portion_ls + 0xC);
    const uint32_t place = ls32(c, context + 0x10), index = place & 0xFFFF, lane = ls32(c, context);
    if (place >> 16 != main_wid || (module != flush_module && module != first_module)) return previous ? previous(c, entry) : 0;
    const bool flush = module == flush_module;
    const uint32_t entries = rd32(rd32(main_list) + 0x30);
    const uint32_t record = in_data(entries) ? rd32(entries + 8 * index + 4) : 0;
    const uint32_t table = ls32(c, user_ls + 0x28), slot = ls32(c, user_ls + 0x24) & 0xFFFF;
    const bool known = flush && table == kick_slots && slot < slots;
    const uint32_t value = known ? rd32(kick_slots + 4 * slot) : 0;
    put(job_start, lane << 1 | flush, index, record, in_data(record) ? rd16(record + 672) : 0, slot, value,
        ls32(c, user_ls + 4), ls32(c, user_ls + 0x40));
    if (known && (value & 3) != 1) reasons |= inactive_slot;
    const uint32_t replies = c->ch_in_mbox.head;
    const int queued = c->rcv_evt_i;

    c->pc = entry;
    inside = true;
    const int rc = spurs_native_pm_enter_job(c, entry, c->gpr[1]._u32[0], c->gpr[1]._u32[1], context, c->gpr[4]._u32[0]);
    inside = false;

    const bool used = c->ch_in_mbox.head != replies || c->rcv_evt_i != queued;
    put(job_end, lane << 1 | flush, index, slot, known ? rd32(kick_slots + 4 * slot) : 0, used);
    if (flush && used) reasons |= mailbox_used;
    if (rc == SPURS_NATIVE_PM_JOB_HALTED) spu_halt(c);
    if (rc != 0) {
        std::fprintf(stderr, "[mag lab] job at 0x%05X came back at 0x%05X; stopping\n", entry, unsigned(c->pc & 0x3FFFF));
        std::fflush(stderr);
        std::_Exit(86);
    }
    return 1;
}

void watch_slots() {
    while (!frames) std::this_thread::sleep_for(std::chrono::milliseconds(1));
    uint32_t seen[slots + 1];
    for (uint32_t i = 0; i < slots; ++i) seen[i] = rd32(kick_slots + 4 * i);
    seen[slots] = rd32(kick_count);
    for (;;) {
        for (uint32_t i = 0; i <= slots; ++i) {
            const uint32_t value = rd32(i < slots ? kick_slots + 4 * i : kick_count);
            if (value != seen[i]) { put(slot_change, i, seen[i], value); seen[i] = value; }
        }
        pause_briefly(true);
    }
}

/* ---- the log thread ----------------------------------------------------------------------------- */

const char *slot_state(uint32_t value) {
    static const char *const names[] = {"unused", "active", "finished", "3?"};
    return names[value & 3];
}

void print_event(const Event &e, uint64_t base) {
    const uint32_t *v = e.v;
    std::fprintf(stderr, "[mag lab]  %+11.3f ms  ", (double(int64_t(e.ns - base))) / 1e6);
    const char *job = v[0] & 1 ? "flush job" : "first job";
    switch (e.kind) {
    case slot_change:
        if (v[0] == slots) std::fprintf(stderr, "slots given out: %u -> %u (main thread)\n", v[1], v[2]);
        else std::fprintf(stderr, "slot %u: 0x%08X %s -> 0x%08X %s\n", v[0], v[1], slot_state(v[1]), v[2], slot_state(v[2]));
        break;
    case job_start:
        std::fprintf(stderr, "lane %u starts %s at list position %u, record 0x%08X (its own position %d)", v[0] >> 1, job,
                     v[1], v[2], int(v[3]) - 1);
        if (v[0] & 1) std::fprintf(stderr, ", slot %u 0x%08X %s, cursor 0x%08X, groups 0x%08X", v[4], v[5], slot_state(v[5]), v[6], v[7]);
        std::fprintf(stderr, "\n");
        break;
    case job_end:
        std::fprintf(stderr, "lane %u ends %s at list position %u", v[0] >> 1, job, v[1]);
        if (v[0] & 1) std::fprintf(stderr, ", slot %u 0x%08X %s", v[2], v[3], slot_state(v[3]));
        std::fprintf(stderr, "%s\n", v[4] ? ", USED ITS MAILBOX (an assertion does)" : "");
        break;
    case call_start:
        std::fprintf(stderr, "frame end %u: call with list 0x%08X (engine names 0x%08X), first job %s, taken %u of %u, record 0x%08X\n",
                     v[0], v[3], v[2], state_name[v[1] & 3], v[4], v[5], v[6]);
        break;
    case call_end:
        std::fprintf(stderr, "frame end %u: call returned after %u us\n", v[0], v[2]);
        break;
    }
}

void dump_ring(uint32_t why) {
    const uint64_t end = written, base = now_ns(), count = end < 400 ? end : 400;
    std::fprintf(stderr, "[mag lab] RING (%s%s%s), %llu records, times before now:\n",
                 why & inactive_slot ? "flush job started with a slot that is not active; " : "",
                 why & mailbox_used ? "flush job used its mailbox; " : "", why & stalled ? "no frame end for 10 s; " : "",
                 (unsigned long long)count);
    for (uint64_t n = end - count; n < end; ++n) {
        Event copy{};
        const Event &e = ring[n % ring_size];
        if (e.seq != n + 1) continue;
        copy.ns = e.ns; copy.kind = e.kind; std::memcpy(copy.v, e.v, sizeof e.v);
        if (e.seq == n + 1) print_event(copy, base);
    }
    const uint32_t line = rd32(main_list);
    std::fprintf(stderr, "[mag lab] now: list line 0x%08X, taken %u, entries %u; last records: first job 0x%08X, last job 0x%08X; "
                         "gates 0x%08X 0x%08X 0x%08X 0x%08X; slots given out %u\n",
                 line, rd16(line + 0x72), rd16(line + 0x70), rd32(first_job + 0x94), rd32(last_job + 0x94), rd32(gates[0]),
                 rd32(gates[1]), rd32(gates[2]), rd32(gates[3]), rd32(kick_count));
    std::fprintf(stderr, "[mag lab] RING END\n");
    std::fflush(stderr);
}

void summary() {
    std::fprintf(stderr,
                 "[mag lab] frame ends %llu, %llu called with list 0x%08X; first job: no record %llu, done %llu, running %llu, "
                 "not taken up %llu, freed untaken %llu; calls with it pending %llu, %.3f ms in all, longest %.3f ms\n",
                 (unsigned long long)frames.load(), (unsigned long long)own_list_calls.load(), main_list,
                 (unsigned long long)state_count[none].load(), (unsigned long long)state_count[done].load(),
                 (unsigned long long)state_count[running].load(), (unsigned long long)state_count[not_taken].load(),
                 (unsigned long long)freed_untaken.load(), (unsigned long long)blocked_calls.load(),
                 double(blocked_ns.load()) / 1e6, double(longest_ns.load()) / 1e6);
    if (delay_us)
        std::fprintf(stderr, "[mag lab] SPU holds %llu: ended by the frame-end call %llu, a depth flush %llu, the pickup %llu, "
                             "the 100 ms limit %llu\n",
                     (unsigned long long)holds.load(), (unsigned long long)by_call.load(), (unsigned long long)by_depth.load(),
                     (unsigned long long)by_pickup.load(), (unsigned long long)by_cap.load());
    std::fflush(stderr);
}

void log_thread() {
    using namespace std::chrono;
    uint32_t printed = 0, dumps[5] = {};
    uint64_t last_frames = 0, last_holds = 0;
    bool stall_said = false, line_said = false;
    auto next = steady_clock::now();
    for (;;) {
        std::this_thread::sleep_for(milliseconds(50));
        const uint64_t count = frames;
        if (!count) continue;
        if (!line_said) {
            const uint32_t line = rd32(main_list);
            std::fprintf(stderr, "[mag lab] the first job's list 0x%08X has its line at 0x%08X; %u entries, %u taken up\n",
                         main_list, line, in_data(line) ? rd16(line + 0x70) : 0, in_data(line) ? rd16(line + 0x72) : 0);
            line_said = true;
        }
        for (; printed < windows_ready; ++printed) {
            const Window &w = windows[printed];
            std::fprintf(stderr,
                         "[mag lab] RACE OPEN at frame end %llu: first job not taken up (%u of %u); called with list 0x%08X, "
                         "returned after %.3f ms; then taken %u, job %s, record %s\n",
                         (unsigned long long)w.frame, w.before.taken, w.before.end, w.passed, double(w.call_ns) / 1e6,
                         w.taken_after, state_name[w.state_after],
                         w.owner_after == first_job ? "kept" : w.state_after == not_taken ? "FREED UNTAKEN" : "freed");
            std::fflush(stderr);
        }
        const auto now = steady_clock::now();
        const uint64_t last = frame_ns;  /* read first: the clock below must not be behind it */
        const bool stall = last && now_ns() > last + 10000000000ull;
        if (!stall) stall_said = false;
        if (now >= next && (count != last_frames || holds != last_holds || (stall && !stall_said))) {
            last_holds = holds;
            summary();
            last_frames = count;
            next = now + seconds(last_frames < 2 ? 0 : 5);
        }
        uint32_t why = reasons.exchange(0);
        if (stall && !stall_said) { why |= stalled; stall_said = true; }
        for (const uint32_t reason : {inactive_slot, mailbox_used, stalled})
            if (why & reason && ++dumps[reason] > 2) why &= ~reason;  /* two of each kind */
        if (why) {
            std::this_thread::sleep_for(milliseconds(300));  /* what follows belongs in it too */
            why |= reasons.exchange(0);
            dump_ring(why);
        }
    }
}

/* ---- set-up -------------------------------------------------------------------------------------- */

/* The SHA-256 of the policy module image the implementation was written for, as the runtime's
 * runtime/spu/wwsjm/wwsjm_run.inc states it; its public descriptor leaves the field empty. */
constexpr uint8_t image_sha256[32] = {
    0x6a, 0x3a, 0xf9, 0x05, 0x18, 0xaf, 0x72, 0xed, 0x79, 0x0b, 0x36, 0xb2, 0x08, 0x1a, 0xb2, 0x04,
    0x02, 0x37, 0xd3, 0x78, 0xbf, 0x36, 0x44, 0xd4, 0x46, 0x13, 0x56, 0xb4, 0x4b, 0xcf, 0xc5, 0x8a};

[[noreturn]] void refuse(const char *name, const char *value, const char *why) {
    std::fprintf(stderr, "[mag lab] %s=%s refused: %s. Stopping, no run was made.\n", name, value, why);
    std::fflush(stderr);
    std::_Exit(2);
}

/* A whole number from 0 to max; anything else ends the process. */
long read_delay(const char *name, const char *value, long max) {
    char *end = nullptr;
    errno = 0;
    const long n = std::strtol(value, &end, 10);
    if (value[0] < '0' || value[0] > '9' || *end || errno || n > max)
        refuse(name, value, max == max_us ? "it takes a whole number of microseconds, 0 to 200000"
                                          : "it takes a whole number of milliseconds, 0 to 200; use MAG_LAB_JOB_PICKUP_DELAY_US for less than 1 ms");
    return n;
}

uint64_t fnv1a(const uint8_t *p, uint32_t n) {
    uint64_t h = 0xCBF29CE484222325ull;
    for (uint32_t i = 0; i < n; ++i) h = (h ^ p[i]) * 0x100000001B3ull;
    return h;
}

/* The loaded engine must be the one the addresses were read from. */
void check_image() {
    char where[96];
    for (const Code &c : code)
        if (fnv1a(vm_base + c.address, c.size) != c.fnv) {
            std::snprintf(where, sizeof where, "the engine's bytes at 0x%08X are not %s's", c.address, build_name);
            refuse("lab frame-end race", "on", where);
        }
    for (const Word &w : words)
        if (rd32(w.address) != w.value) {
            std::snprintf(where, sizeof where, "the word at 0x%08X is 0x%08X, not 0x%08X as in %s", w.address,
                          rd32(w.address), w.value, build_name);
            refuse("lab frame-end race", "on", where);
        }
}

/* After the engine is loaded, before any guest code runs. */
void on_start(const char *) {
    const char *wait = std::getenv("MAG_FRAME_END_JOB_WAIT"), *pm = std::getenv("PS3RECOMP_SPURS_NATIVE_PM");
    const char *call = wait && !std::strcmp(wait, "0") ? "ORIGINAL call" : "FIXED call";
    if (!delay_us && !trace) {
        std::fprintf(stderr, "[mag lab] frame-end race build 3, %s: MAG_FRAME_END_JOB_WAIT=%s (%s), NO hold, NO job trace: "
                             "inert, nothing installed\n", build_name, wait ? wait : "unset", call);
        std::fflush(stderr);
        return;
    }
    check_image();
    if (spurs_native_pm_mode() != SPURS_NATIVE_PM_ON)
        refuse("PS3RECOMP_SPURS_NATIVE_PM", pm ? pm : "", "the lab code needs the native job manager (1)");
    static spurs_native_pm held = *spurs_wwsjm_native();
    for (int i = 0; i < 32; ++i) held.sha256[i] = image_sha256[i];
    held.run = held_run;
    if (spurs_native_pm_register(&held) != 0) refuse("lab frame-end race", "on", "the job manager could not be registered");
    if (trace) {
        previous = spurs_native_pm_payload_hook();
        spurs_native_pm_set_payload_hook(job_hook);
        std::thread(watch_slots).detach();
    }
    mag_lab_frame_end_before = frame_end_before;
    mag_lab_frame_end_after = frame_end_after;
    std::fprintf(stderr,
                 "[mag lab] frame-end race build 3, %s: MAG_FRAME_END_JOB_WAIT=%s (%s), SPUs held until %ld us after the call%s, "
                 "job trace %s, PS3RECOMP_SPURS_NATIVE_PM=%s; engine checked\n",
                 build_name, wait ? wait : "unset", call, delay_us, delay_us ? "" : " (NO hold)", trace ? "on" : "off",
                 pm ? pm : "unset");
    std::fflush(stderr);
    std::thread(log_thread).detach();
}

const bool installed = [] {
    const char *tracing = std::getenv("MAG_LAB_JOB_TRACE");
    trace = tracing && std::strcmp(tracing, "0") != 0;
    if (trace && std::strcmp(tracing, "1") != 0) refuse("MAG_LAB_JOB_TRACE", tracing, "it takes 0 or 1");
    constexpr const char *ms_name = "MAG_LAB_JOB_PICKUP_DELAY_MS", *us_name = "MAG_LAB_JOB_PICKUP_DELAY_US";
    const char *ms = std::getenv(ms_name), *us = std::getenv(us_name);
    if (ms && us) refuse(us_name, us, "MAG_LAB_JOB_PICKUP_DELAY_MS is set too, and only one of them can be");
    if (us) delay_us = read_delay(us_name, us, max_us);
    else if (ms) delay_us = read_delay(ms_name, ms, max_us / 1000) * 1000;
    MagExtensionCallbacks callbacks{};
    callbacks.start = on_start;
    if (mag_extension_register(&callbacks) != 0) refuse("lab frame-end race", "", "its start callback could not be registered");
    return true;
}();

}  // namespace
