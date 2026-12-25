// Retail 2.12 measurement only. See docs/v212-bulk-clear.md.
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include "ppu_recomp.h"
#include "win32_compat.h"

extern "C" {
extern uint32_t ppu_vm_size, g_barrier_sync_watch, g_null_sweep_hi, g_gcm_consumer_put_wake_ea;
extern int vm_inline_store_ok;
extern const uint64_t* const g_vm_critical_range;
int spu_coh_is_reserved(uint32_t);
void spu_lockline_lock();
void spu_lockline_unlock();
void spu_coh_notify_write(uint32_t);
}

namespace {
constexpr uint32_t bytes = 0x1D0000, line = 128;
using Clock = std::chrono::steady_clock;
struct Picture {
    unsigned calls, marked, late, fallback;
    long long ns, checks_ns, map_ns, fill_ns;
};
struct Timer {
    long long& total;
    Clock::time_point began = Clock::now();
    ~Timer() {
        total += std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - began).count();
    }
};
thread_local Picture stats{};
thread_local unsigned long long picture;
thread_local uint32_t pool;
thread_local ppu_context* pending;
thread_local Clock::time_point start;

bool ordinary(uint32_t ea) {
    // Match the loader's store gates. Reject the entire critical-watch mode.
    if (!vm_base || ea < 0x10000 || ea > 0x30000000 - bytes ||
        (ppu_vm_size && ea + bytes > ppu_vm_size) ||
        !vm_inline_store_ok || g_barrier_sync_watch || g_null_sweep_hi ||
        __atomic_load_n(g_vm_critical_range, __ATOMIC_ACQUIRE) ||
        g_gcm_consumer_put_wake_ea - ea < bytes) return false;

    // A stable pool address doesn't guarantee stable page protections. Measure
    // the full walk separately because Linux VirtualQuery parses /proc/self/maps.
    Timer mapping{stats.map_ns};
    uintptr_t cursor = reinterpret_cast<uintptr_t>(vm_base + ea);
    const uintptr_t end = cursor + bytes;
    while (cursor < end) {
        MEMORY_BASIC_INFORMATION info{};
        if (!VirtualQuery(reinterpret_cast<void*>(cursor), &info, sizeof info) ||
            info.State != MEM_COMMIT || info.Protect != PAGE_READWRITE) return false;
        const uintptr_t base = reinterpret_cast<uintptr_t>(info.BaseAddress);
        if (base > cursor || info.RegionSize > UINTPTR_MAX - base ||
            base + info.RegionSize <= cursor) return false;
        cursor = base + info.RegionSize;
    }
    return true;
}

unsigned scan(uint32_t ea, bool notify) {
    unsigned count = 0;
    for (uint32_t offset = 0; offset < bytes; offset += line) {
        if (!spu_coh_is_reserved(ea + offset)) continue;
        ++count;
        if (notify) {
            spu_lockline_lock();
            spu_coh_notify_write(ea + offset);
            spu_lockline_unlock();
        }
    }
    return count;
}
} // namespace

extern const bool mag_clear_enabled = [] {
    const char* value = std::getenv("MAG_BULK_CLEAR");
    return value && !std::strcmp(value, "1");
}();

void mag_clear_begin(ppu_context* ctx) {
    pending = ctx;
    start = Clock::now();
}

template<class Fill>
static bool try_clear(ppu_context* ctx, Fill fill) {
    if (pending != ctx) return false;
    pending = nullptr;
    const uint32_t ea = uint32_t(ctx->gpr[3]);
    {
        Timer checks{stats.checks_ns};
        if (ctx->gpr[3] != ea || ctx->gpr[4] || ctx->gpr[5] != bytes || (ea & (line - 1)))
            return false;
        ++stats.calls;
        ++stats.fallback;
        if ((pool && ea != pool) || !ordinary(ea)) return false;
        pool = ea;
        const unsigned marked = scan(ea, false);
        stats.marked += marked;
        if (marked) return false;
        --stats.fallback;
    }
    {
        Timer filling{stats.fill_ns};
        fill(vm_base + ea);
        // Order the fill before sampling the bitmap again, including on ARM.
        std::atomic_thread_fence(std::memory_order_seq_cst);
    }
    Timer recheck{stats.checks_ns};
    stats.late += scan(ea, true);
    std::atomic_thread_fence(std::memory_order_release);
    return true;
}

bool mag_clear_try(ppu_context* ctx) {
    return try_clear(ctx, [](uint8_t* dest) { std::memset(dest, 0, bytes); });
}

void mag_clear_end() {
    stats.ns += std::chrono::duration_cast<std::chrono::nanoseconds>(Clock::now() - start).count();
    if (pending) {
        pending = nullptr;
        std::fprintf(stderr, "[bulk-clear] expected clear entry missing, original retained\n");
    }
}

void mag_clear_report() {
    std::fprintf(stderr, "[bulk-clear] picture=%llu matches=%u marked=%u late=%u fallback=%u ns=%lld "
                 "checks_ns=%lld map_ns=%lld fill_ns=%lld\n",
                 ++picture, stats.calls, stats.marked, stats.late, stats.fallback, stats.ns,
                 stats.checks_ns, stats.map_ns, stats.fill_ns);
    stats = {};
}
