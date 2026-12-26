/* Synthetic big-endian guest. Only the model of the original free has a
 * deadline. The shipped hook must keep polling even past its warning. */
#include "ppu_recomp.h"
#include <atomic>
#include <cassert>
#include <chrono>
#include <cstdio>
#include <string>
#include <thread>

using namespace std::chrono_literals;
using Clock = std::chrono::steady_clock;
constexpr uint32_t job = 0x01708D50, list = 0x0168DAC0, pool = 0x017FD880;
constexpr uint32_t line = 0x20000, instance = 0x21000, wid = 1;
constexpr uint32_t request = instance + wid, busy = request + 32;
alignas(128) static uint8_t bytes[pool + 128 + 1024 * 688];
uint8_t *vm_base = bytes;
uint32_t ppu_vm_size = sizeof bytes;
static unsigned sleeps, writes, sample_reads;
static bool change_count;
static std::atomic<unsigned> result{0};
extern "C" void mag_anim_post_list_wait(ppu_context *);
extern "C" void mag_anim_post_list_wait_end();

static void put8(uint32_t a, uint8_t v) { __atomic_store_n(bytes + a, v, __ATOMIC_RELEASE); }
static unsigned get8(uint32_t a) { return __atomic_load_n(bytes + a, __ATOMIC_ACQUIRE); }
static void put16(uint32_t a, uint16_t v) {
    __atomic_store_n(reinterpret_cast<uint16_t*>(bytes + a), __builtin_bswap16(v), __ATOMIC_RELEASE);
}
static void put32(uint32_t a, uint32_t v) { put16(a, v >> 16); put16(a + 2, v); }
static void put64(uint32_t a, uint64_t v) { put32(a, v >> 32); put32(a + 4, v); }

extern "C" uint16_t vm_read16(uint64_t a) {
    assert(a + 2 <= ppu_vm_size && !(a & 1));
    if (change_count && a == line + 0x70 && ++sample_reads == 3) {
        put16(line + 0x70, 8);
        put16(line + 0x72, 8);
    }
    return __builtin_bswap16(__atomic_load_n(reinterpret_cast<uint16_t*>(bytes + a), __ATOMIC_ACQUIRE));
}
extern "C" uint32_t vm_read32(uint64_t a) { return uint32_t(vm_read16(a)) << 16 | vm_read16(a + 2); }
extern "C" uint64_t vm_read64(uint64_t a) { return uint64_t(vm_read32(a)) << 32 | vm_read32(a + 4); }
extern "C" void vm_write16(uint64_t a, uint16_t v) {
    assert(!v && a >= pool + 128 && (a - pool - 128) % 688 == 672);
    ++writes;
    put16(a, v);
}
extern "C" void lv2_syscall(ppu_context *ctx) {
    assert(ctx->gpr[11] == 141 && ctx->gpr[3] == 10);
    ++sleeps;
    std::this_thread::sleep_for(10us);
    ctx->gpr[3] = 0;
}

static uint32_t record(unsigned i) { return pool + 128 + 688 * i; }
static uint32_t word(unsigned i) { return pool + 8 * (i / 64); }
static uint64_t bit(unsigned i) { return uint64_t(1) << (i % 64); }
static void add(unsigned i, unsigned end, unsigned who = job, unsigned where = list) {
    put64(word(i), vm_read64(word(i)) | bit(i));
    put32(record(i) + 648, who);
    put16(record(i) + 672, end);
    put32(record(i) + 676, where);
    put32(who + 0x94, record(i));
}
static bool reached(unsigned end) {
    if (vm_read16(line + 0x72) < end) return false;
    for (unsigned i = 0; i < 6; ++i) if (vm_read16(line + 0x74 + 2 * i) < end) return false;
    return true;
}
static bool original_free() {
    const bool skip = reached(vm_read16(line + 0x70)) && !get8(request) && !get8(busy);
    const auto limit = Clock::now() + 250ms;
    for (unsigned i = 0; i < 1024; ++i) {
        if (!(vm_read64(word(i)) & bit(i)) || vm_read32(record(i) + 648) != job) continue;
        const unsigned end = vm_read16(record(i) + 672);
        while (!skip && !reached(end)) {
            if (Clock::now() > limit) return false;
            std::this_thread::sleep_for(10us);
        }
        put64(word(i), vm_read64(word(i)) & ~bit(i));
    }
    return true;
}

int main(int argc, char **argv) {
    assert(argc == 2);
    const std::string mode = argv[1];
    ppu_context ctx{};
    ctx.thread_id = 1;
    ctx.gpr[3] = (uint64_t(1) << 32) | job;
    ctx.gpr[4] = list;
    ctx.gpr[11] = 123;
    put32(job + 0x9C, list);
    put32(list, line);
    put32(list + 4, instance);
    put32(list + 8, wid);
    for (int i = 0; i < 6; ++i) put16(line + 0x74 + i * 2, 0xffff);
    const unsigned ids[] = {0, 63, 64, 777, 1023};
    for (unsigned i = 0; i < 5; ++i) add(ids[i], 8 + i);
    if (mode == "job") ++ctx.gpr[3];
    if (mode == "list") ++ctx.gpr[4];
    if (mode == "thread") ++ctx.thread_id;
    if (mode == "own") put32(job + 0x9C, list + 8);
    if (mode == "line") put32(list, 0xffffff80);
    if (mode == "unaligned-line") put32(list, line + 4);
    if (mode == "instance") put32(list + 4, sizeof bytes - 128);
    if (mode == "unaligned-instance") put32(list + 4, instance + 4);
    if (mode == "pool") --ppu_vm_size;
    if (mode == "wid") put32(list + 8, 16);
    const ppu_context before = ctx;
    auto hook = [&] {
        mag_anim_post_list_wait(&ctx);
        for (unsigned i = 0; i < 32; ++i) assert(ctx.gpr[i] == before.gpr[i]);
    };
    if (mode == "mixed" || mode == "changed") {
        change_count = mode == "changed";
        if (!change_count) { put16(line + 0x70, 8); put16(line + 0x72, 8); }
        add(2, 9, job + 0x100);
        add(3, 9, job, list + 128);
        add(4, 9);
        put64(pool, vm_read64(pool) & ~bit(4));
        hook();
        assert(!sleeps && vm_read16(record(0) + 672) == 8);
        for (unsigned i = 2; i <= 4; ++i) assert(vm_read16(record(i) + 672) == 9);
        for (unsigned i = 1; i < 5; ++i) assert(!vm_read16(record(ids[i]) + 672));
        assert(writes == 4 && (!change_count || sample_reads >= 5));
        return 0;
    }
    if (mode == "empty") {
        for (unsigned i = 0; i < 16; ++i) put64(pool + 8 * i, 0);
        put8(busy, 1);
        hook();
        assert(!writes && !sleeps);
        return 0;
    }
    const bool stuck = mode == "original" || mode == "off";
    const bool live = mode == "live", pending = mode == "pending";
    const bool lane = mode == "lane", taken = mode == "taken";
    const bool delayed = stuck || live || pending || lane || taken || mode == "hold" ||
                         mode == "running" || mode == "after" || mode == "slow";
    if (!delayed && mode != "idle" && mode != "rebusy") {
        hook(); hook();
        assert(!sleeps && !writes);
        ppu_vm_size = sizeof bytes;
        assert(original_free());
        return 0;
    }
    if (live || lane || taken) {
        put16(line + 0x70, live ? 12 : 1);
        put16(line + 0x72, live || taken ? 0 : 1);
        if (lane) put16(line + 0x74 + 2 * 5, 0);
    }
    std::thread worker;
    const auto start = Clock::now();
    if (delayed) {
        if (pending) put8(request, 1);
        else if (!lane && !taken) put8(busy, 1);
        worker = std::thread([&] {
            if (pending) {
                std::this_thread::sleep_for(30ms);
                put8(busy, 1);
                put8(request, 0);
            }
            if (mode == "after") result.store(42);
            std::this_thread::sleep_for(mode == "slow" ? 1100ms : 150ms);
            if (mode == "running" || live) result.store(42);
            if (live || taken) put16(line + 0x72, live ? 12 : 1);
            if (lane) put16(line + 0x74 + 2 * 5, 0xffff);
            put8(busy, 0);
        });
    }
    if (mode != "original") hook();
    const auto elapsed = Clock::now() - start;
    const bool too_early = mode == "running" && result.load() != 42;
    const bool unfinished = delayed && !stuck && !live &&
        (get8(request) || get8(busy) || elapsed < 150ms || !sleeps || !reached(vm_read16(line + 0x70)));
    if (mode == "rebusy") put8(busy, 1);
    const bool freed = original_free();
    if (freed && mode != "original") mag_anim_post_list_wait_end();
    if (worker.joinable()) worker.join();
    if (too_early) return 12;
    if (unfinished) return 13;
    if (stuck) return !freed && !writes && !sleeps ? 0 : 14;
    if (!freed) return 15;
    if (live) assert(!writes && !sleeps && result == 42 && vm_read16(record(0) + 672) == 8);
    if (mode == "after") assert(result == 42);
    if (mode == "idle") assert(!sleeps && writes == 5);
    if (mode == "rebusy") assert(get8(busy) == 1);
    for (unsigned i = 0; i < 16; ++i) assert(!vm_read64(pool + 8 * i));
}
