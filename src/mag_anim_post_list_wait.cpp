/* Retail 2.12 only. See docs/anim-post-list-wait.md for the ownership and
 * completion conditions that make an old end count safe to clear. */
#include "ppu_recomp.h"

#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>

extern "C" {
extern uint8_t *vm_base;
extern uint32_t ppu_vm_size;
void lv2_syscall(ppu_context *);
}

namespace {
constexpr uint32_t job = 0x01708D50, list = 0x0168DAC0, pool = 0x017FD880;
constexpr uint32_t words = 16, stride = 688, records = pool + words * 8;
constexpr uint32_t owner = 648, end_count = 672, record_list = 676;
constexpr uint32_t submitted = 0x70, taken = 0x72, lanes = 0x74;
constexpr uint32_t ready = 0, contention = 0x20;
using Clock = std::chrono::steady_clock;
using Ns = std::chrono::nanoseconds;
#ifndef MAG_ANIM_POST_LOG_SECONDS
#define MAG_ANIM_POST_LOG_SECONDS 60
#endif

bool enabled() {
    static const bool on = [] {
        const char *value = std::getenv("MAG_ANIM_POST_LIST_WAIT");
        return !value || std::strcmp(value, "0") != 0;
    }();
    return on;
}

bool valid(uint32_t ea, uint32_t size, uint32_t alignment) {
    const uint64_t limit = ppu_vm_size ? ppu_vm_size : (uint64_t(1) << 32);
    return vm_base && ea >= 0x10000 && !(ea % alignment) &&
           uint64_t(ea) + size <= limit && uint64_t(ea) + size <= 0x30000000;
}

enum Fault { thread, bad_job, bad_list, own_list, memory, counter, instance, workload };
void unexpected(Fault fault, const char *field, uint64_t value, uint32_t other = 0) {
    static std::atomic<unsigned> seen{0};
    const unsigned bit = 1u << fault;
    if (!(seen.fetch_or(bit) & bit))
        std::fprintf(stderr, "[mag anim post] unexpected %s 0x%llX / 0x%X, keeping original call\n",
                     field, (unsigned long long)value, other);
}

/* Main owns these records. Scan again after sleeping so an unused slot or a
 * different owner never inherits the decision made before the wait. */
bool old_records(uint16_t count, bool clear) {
    bool found = false;
    for (uint32_t w = 0; w < words; ++w) {
        uint64_t bits = vm_read64(pool + 8 * w);
        while (bits) {
            const uint32_t index = 64 * w + unsigned(__builtin_ctzll(bits));
            bits &= bits - 1;
            const uint32_t r = records + stride * index;
            if (vm_read32(r + owner) != job || vm_read32(r + record_list) != list ||
                vm_read16(r + end_count) <= count) continue;
            if (!clear) return true;
            vm_write16(r + end_count, 0);
            found = true;
        }
    }
    return found;
}

struct Sample {
    uint16_t count, picked, lane[6];
    uint8_t pending, busy;
    bool idle() const {
        if (picked < count || pending || busy) return false;
        for (auto marker : lane) if (marker < count) return false;
        return true;
    }
};

bool sample(uint32_t line, uint32_t spurs, uint32_t wid, Sample &s) {
    s.count = vm_read16(line + submitted);
    s.picked = vm_read16(line + taken);
    for (unsigned i = 0; i < 6; ++i) s.lane[i] = vm_read16(line + lanes + 2 * i);
    std::atomic_thread_fence(std::memory_order_acquire);
    s.pending = __atomic_load_n(vm_base + spurs + ready + wid, __ATOMIC_ACQUIRE);
    s.busy = __atomic_load_n(vm_base + spurs + contention + wid, __ATOMIC_ACQUIRE);
    return vm_read16(line + submitted) == s.count;
}

struct Totals {
    std::atomic<uint64_t> waits{0}, total{0}, longest{0};
    void add(uint64_t ns) {
        ++waits;
        total += ns;
        if (ns > longest) longest = ns;
    }
    void print(const char *label) const {
        std::fprintf(stderr, "[mag anim post] %s %llu waits, %.3f ms total, longest %.3f ms\n",
                     label, (unsigned long long)waits.load(), total.load() / 1e6, longest.load() / 1e6);
    }
};
Totals session, period;
Clock::time_point period_start;
thread_local bool check_period;
void at_exit() { if (session.waits) session.print("session"); }

void wait_for_idle(ppu_context *ctx, uint32_t line, uint32_t spurs, uint32_t wid) {
    Sample s{};
    bool waiting = false, warned = false;
    Clock::time_point start;
    for (;;) {
        if (!sample(line, spurs, wid, s)) continue;
        if (s.idle()) {
            old_records(s.count, true);
            break;
        }
        if (!waiting) {
            waiting = true;
            start = Clock::now();
            if (!period.waits) period_start = start;
            if (!session.waits) {
                std::fprintf(stderr, "[mag anim post] first wait for Main workload %u\n", wid);
                std::fflush(stderr);
                std::atexit(at_exit);
            }
        }
        if (!warned && Clock::now() - start >= std::chrono::seconds(1)) {
            warned = true;
            std::fprintf(stderr, "[mag anim post] still waiting after 1 s, wid=%u submitted=%u taken=%u "
                         "lanes=%u,%u,%u,%u,%u,%u request=%u busy=%u\n", wid, s.count, s.picked,
                         s.lane[0], s.lane[1], s.lane[2], s.lane[3], s.lane[4], s.lane[5], s.pending, s.busy);
        }
        /* Take the normal guest syscall path, including shutdown handling. */
        const uint64_t arg = ctx->gpr[3], number = ctx->gpr[11];
        ctx->gpr[3] = 10;
        ctx->gpr[11] = 141;
        lv2_syscall(ctx);
        ctx->gpr[11] = number;
        ctx->gpr[3] = arg;
    }
    if (waiting) {
        auto elapsed = std::chrono::duration_cast<Ns>(Clock::now() - start).count();
        period.add(elapsed);
        session.add(elapsed);
    }
}
}  // namespace

extern "C" void mag_anim_post_list_wait(ppu_context *ctx) {
    check_period = false;
    if (!enabled()) return;
    if (ctx->thread_id != 1) return unexpected(thread, "thread", ctx->thread_id);
    const uint32_t arg = uint32_t(ctx->gpr[3]), named = uint32_t(ctx->gpr[4]);
    if (arg != job) return unexpected(bad_job, "job/list", arg, named);
    if (named != list) return unexpected(bad_list, "job/list", arg, named);
    if (!valid(job, 0xA0, 4) || !valid(list, 12, 4) || !valid(pool, 128 + 1024 * stride, 128))
        return unexpected(memory, "pool/VM size", pool, ppu_vm_size);
    const uint32_t own = vm_read32(job + 0x9C);
    if (own != list) return unexpected(own_list, "own list", own);
    const uint32_t line = vm_read32(list), spurs = vm_read32(list + 4), wid = vm_read32(list + 8);
    if (!valid(line, 128, 128)) return unexpected(counter, "counter line", line);
    if (!valid(spurs, 4096, 128)) return unexpected(instance, "SPURS instance", spurs);
    if (wid > 15) return unexpected(workload, "workload", wid);
    check_period = true;
    if (old_records(vm_read16(line + submitted), false)) wait_for_idle(ctx, line, spurs, wid);
}

extern "C" void mag_anim_post_list_wait_end() {
    if (check_period && period.waits &&
        Clock::now() - period_start >= std::chrono::seconds(MAG_ANIM_POST_LOG_SECONDS)) {
        period.print("period");
        period.waits = period.total = period.longest = 0;
    }
    check_period = false;
}
