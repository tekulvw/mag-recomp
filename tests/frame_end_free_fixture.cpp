/* A manufactured model of the frame-end job free (docs/frame-end-job-free.md): a job list one SPU
 * works through, a record pool that hands out the lowest free record, and a free that waits only
 * for the list it is told. It drives the shipped hook (src/mag_frame_end_free.cpp) and says
 * whether the frame's last job was ever run, the condition the engine's main thread waits for.
 *
 * argv: frames, SPU delay before each pickup in steps, then any of bad-list, no-hook, unsubmitted,
 * twice (the first job is submitted again just before the frame end) and line=<address>. */
#include "ppu_recomp.h"
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <vector>

extern "C" void mag_frame_end_job_free(ppu_context *);
extern "C" void mag_frame_end_job_freed(void);

static std::map<uint32_t, uint8_t> memory;
extern "C" uint16_t vm_read16(uint64_t a) { return uint16_t(memory[uint32_t(a)] << 8 | memory[uint32_t(a) + 1]); }
extern "C" uint32_t vm_read32(uint64_t a) { return uint32_t(vm_read16(a)) << 16 | vm_read16(a + 2); }
static void put16(uint32_t a, uint32_t v) { memory[a] = uint8_t(v >> 8); memory[a + 1] = uint8_t(v); }
static void put32(uint32_t a, uint32_t v) { put16(a, v >> 16); put16(a + 2, v & 0xFFFF); }

#if defined(MAG_RETAIL_V212)
constexpr uint32_t first_job = 0x0176A430, wrong_list = 0x01768CF0, list = 0x01768C00;
#else
constexpr uint32_t first_job = 0x01F6C560, wrong_list = 0x01E82EF0, list = 0x01E82E00;
#endif
constexpr uint32_t last_job = 0x02000000, records = 0x02002000, record_bytes = 688;
static uint32_t line = 0x155EBE00;  /* the list's cache line, where a 2.12 engine really has it */

static bool used[4];
static std::vector<uint32_t> entries;  /* the record each entry names; read when it is picked up */
static uint32_t taken;                 /* entries picked up */
static int delay, until_pickup;
static uint32_t first_runs, first_submitted;
static bool last_ran;

static uint32_t submit(uint32_t job) {
    uint32_t i = 0;
    while (used[i]) if (++i == 4) { std::puts("pool full"); std::exit(3); }
    used[i] = true;
    const uint32_t record = records + i * record_bytes;
    entries.push_back(record);
    put32(record + 648, job); put16(record + 672, uint32_t(entries.size())); put32(record + 676, list);
    put32(job + 0x94, record); put32(job + 0x9C, list);
    return record;
}
/* One step of the SPU: it picks an entry up after the delay and finishes it at the next step. The
 * last job may only finish after every submission of the first one ran. */
static bool lane_busy;
static uint32_t lane_job;
static void step() {
    if (lane_busy) {
        if (lane_job == last_job && first_runs < first_submitted) return;  /* waits for it for ever */
        if (lane_job == last_job) last_ran = true; else ++first_runs;
        lane_busy = false; put16(line + 0x74, 0xFFFF); until_pickup = delay;
        return;
    }
    if (taken == entries.size() || until_pickup-- > 0) return;
    lane_job = vm_read32(entries[taken] + 648);
    lane_busy = true; ++taken;
    put16(line + 0x72, taken); put16(line + 0x74, taken - 1);
}
static bool done(uint32_t end) { return taken >= end && !(lane_busy && taken - 1 < end); }
/* The engine's free: nothing to wait for when the list it is told is done. */
static bool wait_and_free(uint32_t job, uint32_t told) {
    const bool skip = told != list || done(uint32_t(entries.size()));
    for (uint32_t i = 0; i < 4; ++i) {
        const uint32_t record = records + i * record_bytes;
        if (!used[i] || vm_read32(record + 648) != job) continue;
        for (int steps = 0; !skip && !done(vm_read16(record + 672)); step())
            if (++steps > 10000) return false;
        put32(record + 648, 0);
        used[i] = false;
    }
    return true;
}

int main(int argc, char **argv) {
    const int count = std::atoi(argv[1]);
    delay = std::atoi(argv[2]);
    const auto mode = [&](const char *name) {
        for (int i = 3; i < argc; ++i) if (!std::strcmp(argv[i], name)) return true;
        return false;
    };
    for (int i = 3; i < argc; ++i)
        if (!std::strncmp(argv[i], "line=", 5)) line = uint32_t(std::strtoul(argv[i] + 5, nullptr, 16));
    put32(list, line); put32(wrong_list, 0x02001100);
    int pool_used = 0;
    for (int frame = 0; frame < count; ++frame) {
        entries.clear(); taken = 0; lane_busy = last_ran = false; until_pickup = delay;
        first_runs = first_submitted = 0;
        put16(line + 0x72, 0);
        for (int lane = 0; lane < 6; ++lane) put16(line + 0x74 + 2 * lane, 0xFFFF);
        if (!mode("unsubmitted")) { submit(first_job); ++first_submitted; }
        for (int i = 0; i < 3; ++i) step();  /* the rest of the frame's work */
        if (mode("twice")) { submit(first_job); ++first_submitted; }
        ppu_context ctx{};
        ctx.gpr[3] = 0xFFFFFFFF00000000ull | first_job;  /* only the low words are addresses */
        ctx.gpr[4] = mode("bad-list") ? wrong_list + 0x50 : wrong_list;
        const uint64_t told = ctx.gpr[4];
        if (!mode("no-hook")) mag_frame_end_job_free(&ctx);
        if (ctx.gpr[3] != (0xFFFFFFFF00000000ull | first_job)) { std::puts("job changed"); return 4; }
        if (mode("bad-list") && ctx.gpr[4] != told) { std::puts("foreign call changed"); return 4; }
        if (!wait_and_free(first_job, uint32_t(ctx.gpr[4]))) { std::puts("free never ended"); return 5; }
        if (!mode("no-hook")) mag_frame_end_job_freed();
        submit(last_job);
        for (int steps = 0; !last_ran; step())
            if (++steps > 10000) { std::printf("frozen at frame %d\n", frame + 1); std::fflush(stdout); std::exit(1); }
        if (!wait_and_free(last_job, list)) return 5;
        for (const bool u : used) pool_used += u;
    }
    std::printf("ran %d frames, %d records left\n", count, pool_used);
    return 0;
}
