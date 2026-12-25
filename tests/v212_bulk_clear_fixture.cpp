// Synthetic VM. The original routine is a counter so partial writes are visible.
#include "v212_bulk_clear.cpp"
#include <cassert>

void func_001B2624(ppu_context*);
void func_00AFA928(ppu_context*);
constexpr uint32_t dest = 0x10080;
alignas(128) static uint8_t arena[dest + bytes + 256];
static bool hole, decommitted, locked;
static unsigned queried, checks, signals;
static bool marks[bytes / line];
static uint64_t watch;
unsigned original, stubs;
extern "C" {
uint8_t* vm_base = arena;
uint32_t ppu_vm_size = sizeof arena, g_barrier_sync_watch, g_null_sweep_hi, g_gcm_consumer_put_wake_ea;
int vm_inline_store_ok = 1;
const uint64_t* const g_vm_critical_range = &watch;
int spu_coh_is_reserved(uint32_t a) {
    assert(a == dest + (checks++ % (bytes / line)) * line);
    return marks[(a - dest) / line];
}
void spu_lockline_lock() { assert(!locked); locked = true; }
void spu_lockline_unlock() { assert(locked); locked = false; }
void spu_coh_notify_write(uint32_t a) {
    assert(locked && marks[(a - dest) / line]);
    assert(arena[dest + bytes - 1] == 0);
    ++signals;
    // A peer following the notification must never be overwritten by a retry.
    arena[a] = 42;
}
}

int VirtualQuery(void* p, MEMORY_BASIC_INFORMATION* info, size_t) {
    ++queried;
    const bool middle = p != arena + dest;
    *info = {p, bytes / 2, decommitted && middle ? 0 : MEM_COMMIT,
             hole && middle ? 0 : PAGE_READWRITE};
    return 1;
}

int main(int, char** argv) {
    const bool enabled = *argv[1] == '1';
    ppu_context ctx{};
    ctx.gpr[3] = dest;
    ctx.gpr[5] = bytes;
    auto run = [&](bool fast) {
        std::memset(arena, 0x55, sizeof arena);
        const auto before = original, calls = stubs;
        checks = 0;
        func_001B2624(&ctx);
        assert(original == before + !fast && stubs == calls + 1);
        for (unsigned i = 0; i < sizeof arena; ++i)
            assert(arena[i] == ((fast && i >= dest && i < dest + bytes) ? 0 : 0x55));
    };
    run(enabled);
    if (!enabled) {
        assert(!queried && !checks && !signals);
        return 0;
    }
    assert(checks == 2 * bytes / line && ctx.gpr[3] == dest);
    ctx.gpr[5] -= 128; run(false); ctx.gpr[5] = bytes;
    ctx.gpr[4] = 0xff; run(false); ctx.gpr[4] = 0;
    ctx.gpr[3] += 1; run(false);
    ctx.gpr[3] = dest + line; run(false); ctx.gpr[3] = dest;
    ctx.gpr[3] = (1ull << 32) + dest; run(false); ctx.gpr[3] = dest;
    ctx.lr = 0x001A0D78;
    const auto before = original;
    func_00AFA928(&ctx); // Same arguments and LR outside the caller.
    assert(original == before + 1);
    marks[73] = marks[bytes / line - 1] = true;
    run(false);
    assert(checks == bytes / line && signals == 0);
    marks[73] = marks[bytes / line - 1] = false;
    const auto before_change = queried;
    hole = true; run(false); hole = false;
    decommitted = true; run(false); decommitted = false;
    assert(queried == before_change + 4);
    ppu_vm_size = dest + bytes - 1; run(false); ppu_vm_size = sizeof arena;
    g_gcm_consumer_put_wake_ea = dest + 1024; run(false); g_gcm_consumer_put_wake_ea = 0;
    watch = 1; run(false); watch = 0;
    vm_inline_store_ok = 0; run(false); vm_inline_store_ok = 1;
    run(true);
    checks = 0;
    std::memset(arena, 0x55, sizeof arena);
    mag_clear_begin(&ctx);
    const bool done = try_clear(&ctx, [](uint8_t* p) {
        std::memset(p, 0, bytes / 2);
        marks[2] = marks[bytes / line - 1] = true;
        std::memset(p + bytes / 2, 0, bytes / 2);
    });
    mag_clear_end();
    mag_clear_report();
    assert(done && !locked && checks == 2 * bytes / line && signals == 2);
    assert(arena[dest + 2 * line] == 42 && arena[dest + bytes - line] == 42);
}
